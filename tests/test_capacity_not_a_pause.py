"""D116 (#253): "Selected model is at capacity" before a finished Codex reply is no quota pause.

A fake `codex` executable prints what Codex prints; the real run_codex and the real dispatch judge it. No model runs.
"""
from __future__ import annotations

import json
import os
import shlex
import unittest
from types import SimpleNamespace
from unittest import mock

from agents_inc.install import dispatch
from tests.test_dispatch_cli import GOOD_REPORT
from tests.test_dispatch_snapshot_trust import DispatchBase

CAPACITY = "Selected model is at capacity. Please try a different model."
RETRY = f"Reconnecting... 1/5 ({CAPACITY})"  # the text Codex gives a try that it repeats
SPENT = "You've hit your usage limit. Upgrade or try again at 5:00 PM."
RATE_LINES = ("429 Too Many Requests", "Rate limit reached for requests. Retrying.", "too many requests")
THREAD = {"type": "thread.started", "thread_id": "0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"}


def error(message):
    return {"type": "error", "message": message}


@unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX process or sandbox support")
class CapacityTest(DispatchBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {dispatch.ALLOW_SANDBOXED_ENV: "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        health = mock.patch("agents_inc.free_health.report")
        self.health = health.start()
        self.addCleanup(health.stop)

    def codex(self, *events, reply="", rc=0, stderr=""):
        """Run one dispatch on a fake `codex exec --json -o FILE`; return its exit code, outcome and reason."""
        exe, last, log, err = (self.root / name for name in ("codex", "reply.md", "events.jsonl", "err.txt"))
        last.write_text(reply, encoding="utf-8")
        log.write_text("".join(json.dumps(event) + "\n" for event in (THREAD, *events)), encoding="utf-8")
        err.write_text(stderr, encoding="utf-8")
        files = [shlex.quote(str(path)) for path in (last, log, err)]
        exe.write_text('#!/bin/sh\nout=""; prev=""\nfor a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done\n'
                       f'cat >/dev/null\ncat {files[0]} >"$out"\ncat {files[1]}\ncat {files[2]} >&2\nexit {rc}\n',
                       encoding="utf-8")
        exe.chmod(0o755)
        with mock.patch("agents_inc.install.receipt.InstallReceipt.load", return_value=SimpleNamespace(codex_path=exe)), \
                mock.patch("agents_inc.install.cli._efforts", return_value={slug: ["medium"] for slug in self.slugs()}):
            code, self.out, _ = self.main("--slots", str(self.slots()), "--model", "terra", "--cwd", str(self.repo),
                                          "--run-dir", str(self.runs))
        spec = self.spec()
        return code, spec["outcome"], spec.get("reason")

    @staticmethod
    def slugs():
        from agents_inc.install.runtime import load_model_map
        return load_model_map().values()

    def test_capacity_line_before_a_finished_reply_is_no_pause(self):
        self.assertEqual(self.codex(error(RETRY), {"type": "turn.completed"}, reply=GOOD_REPORT), (0, "green", None), self.out)
        self.health.assert_not_called()

    def test_capacity_line_on_stderr_before_a_finished_reply_is_no_pause(self):
        self.assertEqual(self.codex(reply=GOOD_REPORT, stderr=f"ERROR: {RETRY}\n"), (0, "green", None), self.out)

    def test_finished_reply_without_a_worker_count_names_its_own_fault(self):
        got = self.codex(error(RETRY), {"type": "turn.completed"}, reply="Done, but the report lines are missing.\n")
        self.assertEqual(got, (1, "red", "workers-spawned-missing"), self.out)

    def test_capacity_stop_without_a_reply_is_a_pause(self):
        got = self.codex(error(CAPACITY), {"type": "turn.failed", "error": {"message": CAPACITY}}, rc=1)
        self.assertEqual(got, (75, "red", "quota-paused"), self.out)
        self.health.assert_called_once()

    def test_capacity_line_with_exit_0_and_an_empty_reply_is_a_pause(self):
        self.assertEqual(self.codex(error(RETRY)), (75, "red", "quota-paused"), self.out)

    def test_capacity_line_with_a_non_zero_exit_is_a_pause(self):
        self.assertEqual(self.codex(error(CAPACITY), reply=GOOD_REPORT, rc=1), (75, "red", "quota-paused"), self.out)

    def test_capacity_line_and_a_usage_limit_stop_is_a_pause(self):
        for rc in (0, 1):
            with self.subTest(rc=rc):
                got = self.codex(error(RETRY), error(SPENT), reply=GOOD_REPORT, rc=rc)
                self.assertEqual(got, (75, "red", "quota-paused"), self.out)
            for path in self.runs.iterdir():
                path.rename(self.root / f"done-{rc}")

    def test_rate_limit_line_before_a_finished_reply_is_no_pause(self):
        for n, line in enumerate(RATE_LINES):
            with self.subTest(line=line):
                got = self.codex(error(line), {"type": "turn.completed"}, reply=GOOD_REPORT, stderr=f"ERROR: {line}\n")
                self.assertEqual(got, (0, "green", None), self.out)
                self.health.assert_not_called()
            for path in self.runs.iterdir():
                path.rename(self.root / f"rate-{n}")

    def test_rate_limit_line_without_a_finished_reply_is_a_pause(self):
        cases = {"empty reply": ("", 0), "no reply, failed": ("", 1), "cut-off reply": (GOOD_REPORT[:40], 1),
                 "whole reply, failed": (GOOD_REPORT, 1)}
        for n, (name, (reply, rc)) in enumerate(cases.items()):
            with self.subTest(name=name):
                got = self.codex(error(RATE_LINES[0]), reply=reply, rc=rc)
                self.assertEqual(got, (75, "red", "quota-paused"), self.out)
            for path in self.runs.iterdir():
                path.rename(self.root / f"cut-{n}")

    def test_a_failed_turn_is_not_finished_whatever_the_exit_code(self):
        failed = {"type": "turn.failed", "error": {"message": RATE_LINES[0]}}
        self.assertEqual(self.codex(failed, reply=GOOD_REPORT, rc=0), (75, "red", "quota-paused"), self.out)

    def test_capacity_text_quoted_in_the_report_changes_nothing(self):
        report = GOOD_REPORT.replace("OUT OF SCOPE", f"The log said: ERROR: {CAPACITY} OUT OF SCOPE", 1)
        self.assertEqual(self.codex({"type": "turn.completed"}, reply=report), (0, "green", None), self.out)


if __name__ == "__main__":
    unittest.main()
