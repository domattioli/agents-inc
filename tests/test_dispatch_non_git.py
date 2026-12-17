"""Dispatch from a non-git cwd: a read-only delegate runs with the snapshot skipped; a writing one is refused before
launch. A git cwd (a subdirectory included) keeps capture and verify. Temp dirs and fake launches only."""
from __future__ import annotations
import io
import json
import os
import subprocess
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import dispatch, free_launch
from tests.test_dispatch_cli import EXAMPLE, GOOD_REPORT
from tests.test_dispatch_snapshot_trust import DispatchBase


NEVER = "a non-git dispatch never runs there"  # the refusal text of every protected cwd class


class Recorder:
    """A launch() stand-in that records each call's kind, prompt and keyword arguments."""

    def __init__(self):
        self.calls = []

    def __call__(self, kind, model, effort, cwd, prompt, run_dir, *a, **k):
        self.calls.append({"kind": kind, "prompt": prompt, "cwd": cwd, "kw": k})
        return {"rc": 0, "stdout": GOOD_REPORT, "stderr": "", "argv": [], "session_id": "sess-1"}


class NonGitBase(DispatchBase):
    def setUp(self):
        super().setUp()
        self.plain = self.root / "plain"
        self.plain.mkdir()
        (self.plain / "notes.txt").write_text("hello\n", encoding="utf-8")
        if dispatch.in_git_work_tree(self.plain) is not False:  # a skip here would hide every test below
            self.fail(f"{self.plain} is not a clear non-git dir; the non-git tests cannot run")

    def ro_slots(self, **extra) -> Path:
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data.update(extra)
        path = self.root / "slots.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def go(self, model, slots, cwd=None):
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, out, err = self.main("--slots", str(slots), "--model", model, "--cwd", str(cwd or self.plain),
                                     "--run-dir", str(self.runs))
        return rc, out, err, rec


class ReadOnlyRunsTest(NonGitBase):
    def _assert_skipped(self, rc, out, rec, kind):
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        self.assertEqual(len(rec.calls), 1, out)
        self.assertEqual(rec.calls[0]["kind"], kind)
        self.assertTrue(rec.calls[0]["kw"].get("read_only"))
        spec = self.spec()
        self.assertEqual(spec["snapshot"], "skipped")
        self.assertEqual(spec["snapshot_skip_reason"], "non-git cwd, read-only delegate")
        self.assertEqual((spec["outcome"], spec["reason"]), ("unverified", "snapshot-skipped"))
        self.assertFalse((self.run_dir() / "snapshot.json").exists())
        self.assertIn("snapshot=skipped outcome=unverified reason=snapshot-skipped detail=non-git_cwd,_read-only_delegate", out)
        self.assertNotIn("fatal", out)
        prompt = rec.calls[0]["prompt"]
        self.assertNotIn("<snapshot>", prompt)
        self.assertNotIn("snapshot.json", prompt)
        self.assertNotIn("SNAPSHOT VERIFIER", prompt)
        self.assertIn("SNAPSHOT: skipped (non-git cwd, read-only delegate)", prompt)
        trust = json.loads((self.state / "dispatch-runs" / spec["run_id"] / "trust.json").read_text(encoding="utf-8"))
        self.assertEqual(trust["snapshot"], "skipped")
        return spec

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_claude_plan_mode_runs_read_only(self):
        rc, out, _, rec = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"))
        spec = self._assert_skipped(rc, out, rec, "claude")
        self.assertEqual(spec["allowed_tools"], ["Read", "Glob", "Grep"])
        for denied in ("Bash", "Edit", "Write", "NotebookEdit"):
            self.assertIn(denied, spec["disallowed_tools"])

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_codex_without_write_runs(self):
        rc, out, _, rec = self.go("luna", self.ro_slots(CODEX_WRITE="no"))
        self._assert_skipped(rc, out, rec, "codex")
        self.assertNotIn("codex_write", rec.calls[0]["kw"])

    def test_resume_of_skipped_run_stays_skipped(self):
        self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"))
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, out, _ = self.main("--resume", self.run_dir().name, "--message", "go on", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        self.assertTrue(rec.calls[0]["kw"].get("read_only"))
        self.assertIn("snapshot=skipped outcome=unverified reason=snapshot-skipped", out)

    def test_resume_refuses_forged_write_grant(self):
        self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"))
        path = self.run_dir() / "run.json"
        spec = json.loads(path.read_text(encoding="utf-8"))
        spec["permission_mode"] = "acceptEdits"
        path.write_text(json.dumps(spec), encoding="utf-8")
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, _, err = self.main("--resume", self.run_dir().name, "--message", "go on", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_REFUSED)
        self.assertEqual(rec.calls, [])
        self.assertIn(".scratch/<task>/", err)


class WritingRunsRefusedTest(NonGitBase):
    def _assert_refused(self, rc, out, err, rec):
        self.assertEqual(rc, dispatch.EXIT_REFUSED, out + err)
        self.assertEqual(rec.calls, [])
        self.assertIn("refused refused-non-git", out)
        self.assertIn("dispatch from a git repository", out)
        self.assertIn("git-ignored .scratch/<task>/", out)
        self.assertNotIn("fatal", out + err)
        self.assertEqual(self.spec()["outcome"], "refused-non-git")

    def test_claude_accept_edits_refused(self):
        self._assert_refused(*self.go("haiku", self.ro_slots()))

    def test_codex_write_refused(self):
        self._assert_refused(*self.go("luna", self.ro_slots(CODEX_WRITE="yes")))

    def test_gates_refused(self):
        self._assert_refused(*self.go("haiku", self.ro_slots(PERMISSION_MODE="plan",
                                                            GATES=[{"argv": ["true"]}])))

    def test_bash_allow_refused(self):
        self._assert_refused(*self.go("haiku", self.ro_slots(PERMISSION_MODE="plan", BASH_ALLOW=["ls"])))


class GitCwdUnchangedTest(NonGitBase):
    def test_subdirectory_of_repo_captures_and_verifies(self):
        sub = self.repo / "sub" / "deeper"
        sub.mkdir(parents=True)
        self.assertTrue(dispatch.in_git_work_tree(sub))
        rc, out, _, rec = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=sub)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        spec = self.spec()
        self.assertNotEqual(spec["snapshot"], "skipped")
        self.assertTrue((self.run_dir() / "snapshot.json").is_file())
        self.assertIn("snapshot=clean", out)
        self.assertFalse(rec.calls[0]["kw"].get("read_only"))
        self.assertIn("SNAPSHOT VERIFIER", rec.calls[0]["prompt"])

    def test_forged_skip_in_git_cwd_resume_refused(self):  # F3
        rc, out, _, _ = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=self.repo)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        path = self.run_dir() / "run.json"
        spec = json.loads(path.read_text(encoding="utf-8"))
        spec["snapshot"] = "skipped"
        path.write_text(json.dumps(spec), encoding="utf-8")
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, out, err = self.main("--resume", self.run_dir().name, "--message", "go on", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_REFUSED, out + err)
        self.assertEqual(rec.calls, [])

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_resume_after_repo_removed_is_refused(self):
        work = self.repo
        rc, out, _, _ = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=work)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        shutil.rmtree(work / ".git")
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, _, err = self.main("--resume", self.run_dir().name, "--message", "go on", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_REFUSED)
        self.assertEqual(rec.calls, [])
        self.assertIn("refused-non-git", err)

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_resume_of_captured_read_only_run_after_repo_removed_is_refused(self):
        rc, out, _, _ = self.go("luna", self.ro_slots(CODEX_WRITE="no"), cwd=self.repo)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        shutil.rmtree(self.repo / ".git")
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, _, err = self.main("--resume", self.run_dir().name, "--message", "go on", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_REFUSED)
        self.assertEqual(rec.calls, [])
        self.assertIn("can no longer verify", err)


class FreePathTest(NonGitBase):
    """The free path through _run_dir_phase and _run_free_phase, with the wrapper and its pre-checks stubbed."""

    def _go_free(self, cwd, **extra):
        slug = next(iter(free_launch.FREE_MODELS))
        calls = []

        def run_free(spec, prompt, run_dir, cwd, timeout=None):
            calls.append(prompt)
            (Path(run_dir) / "stdout.md").write_text("ok reply", encoding="utf-8")
            return {"rc": 0, "stdout": "ok reply", "stderr": "", "argv": ["wrapper"], "wrapper": "w",
                    "wrapper_sha256": "0" * 64, "session_id": None}
        with mock.patch.object(free_launch, "pre_checks", return_value=None), \
                mock.patch.object(free_launch, "build_input_section", return_value=("", [])), \
                mock.patch.object(free_launch, "pre_launch_hold", return_value=None), \
                mock.patch.object(free_launch, "reachability_hold", return_value=None), \
                mock.patch.object(free_launch, "run_free", side_effect=run_free):
            rc, out, err = self.main("--slots", str(self.ro_slots(PERMISSION_MODE="plan", **extra)), "--model", slug,
                                     "--cwd", str(cwd), "--run-dir", str(self.runs))
        return rc, out, err, calls

    def test_free_non_git_skips_capture(self):
        rc, out, err, calls = self._go_free(self.plain)
        self.assertEqual(len(calls), 1, out + err)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out + err)
        spec = self.spec()
        self.assertEqual((spec["snapshot"], spec["reason"]), ("skipped", "snapshot-skipped"))
        self.assertFalse((self.run_dir() / "snapshot.json").exists())
        self.assertIn("snapshot=skipped", out)

    def test_free_non_git_with_gates_refused(self):
        rc, out, err, calls = self._go_free(self.plain, GATES=[{"argv": ["true"]}])
        self.assertEqual(rc, dispatch.EXIT_REFUSED, out + err)
        self.assertEqual(calls, [])
        self.assertIn(".scratch/<task>/", out)

    def test_free_git_cwd_captures(self):
        rc, out, err, calls = self._go_free(self.repo)
        self.assertEqual(len(calls), 1, out + err)
        self.assertTrue((self.run_dir() / "snapshot.json").is_file())
        self.assertIn("snapshot=clean", out)


class MoreNonGitTest(NonGitBase):
    def test_resume_after_cwd_became_git_refused(self):  # F3
        rc, out, _, _ = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        subprocess.run(["git", "init", "-q", str(self.plain)], check=True)
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, out, err = self.main("--resume", self.run_dir().name, "--message", "go on", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_REFUSED, out + err)
        self.assertEqual(rec.calls, [])
        self.assertIn("now (or may be) a git work tree", err)

    def test_verify_red_when_cwd_now_git_with_skipped_trust(self):
        rc, out, _, _ = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        subprocess.run(["git", "init", "-q", str(self.plain)], check=True)
        rc, log, snap = dispatch._snapshot_verify(self.spec(), self.run_dir())
        self.assertEqual(rc, 1, log)
        self.assertTrue(snap.startswith("ERROR"), snap)

    def test_ledger_row_of_skipped_run(self):
        from agents_inc import host_ledger
        rc, out, _, _ = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        row = host_ledger.dispatch_return_row(self.spec())
        self.assertEqual(row["status"], "unverified")
        self.assertIsNone(row["verdict"])
        self.assertEqual(row["gate_reason"], "snapshot-skipped")

    def test_lead_refused_on_non_git(self):
        slots = self.ro_slots(PERMISSION_MODE="plan", ALLOWLIST="luna, haiku", FAN_OUT="width 1, total 2, depth 1")
        rc, out, _, rec = self.go("sonnet", slots, cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_REFUSED, out)
        self.assertIn("a Lead runs Workers", out)
        self.assertEqual(rec.calls, [])

    def test_home_and_root_refused(self):  # F7
        for cwd, word in ((Path.home(), "home directory"), (Path("/"), "filesystem root")):
            with self.subTest(cwd=cwd), mock.patch.object(dispatch, "in_git_work_tree", return_value=False):
                rc, out, _, rec = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=cwd)
                self.assertEqual(rc, dispatch.EXIT_REFUSED, out)
                self.assertEqual(rec.calls, [])
                self.assertIn(word, out)
                self.assertNotIn("not read-only", out)  # L4: its own message


class CwdScopeTest(NonGitBase):
    """M1, F7: cwds a read-only delegate must not read, on a fresh run and on resume. HOME is the temp root here."""

    def _refused(self, cwd, word):
        rc, out, _, rec = self.go("terra", self.ro_slots(CODEX_WRITE="no"), cwd=cwd)
        self.assertEqual(rc, dispatch.EXIT_REFUSED, out)
        self.assertEqual(rec.calls, [])
        self.assertIn(word, out)
        self.assertNotIn("not read-only", out)

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_credential_dirs_refused(self):
        for name in (".codex", ".claude", ".ssh", ".config", ".local"):
            with self.subTest(name=name):
                d = self.root / name / "sub"
                d.mkdir(parents=True)
                self._refused(d, "a non-git dispatch never runs there")

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_symlink_into_credential_dir_refused(self):
        (self.root / ".codex").mkdir()
        link = self.plain / "codexlink"
        link.symlink_to(self.root / ".codex")
        self._refused(link, "a non-git dispatch never runs there")

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_symlink_to_home_refused(self):
        link = self.plain / "homelink"
        link.symlink_to(self.root)
        self._refused(link, "home directory")

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_parent_of_home_refused(self):
        with mock.patch.object(dispatch, "in_git_work_tree", return_value=False):
            self._refused(self.root.parent, "home directory or a parent")

    def _case_insensitive(self) -> bool:
        probe = self.root / "CaseProbe"
        probe.mkdir()
        try:
            return (self.root / "caseprobe").exists()
        finally:
            probe.rmdir()

    def _resume_refused(self, cwd, word):
        """A first turn skipped in plain, then run.json's cwd moved to cwd: the resume must refuse before launch."""
        rc, out, _, _ = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        path = self.run_dir() / "run.json"
        spec = json.loads(path.read_text(encoding="utf-8"))
        spec["cwd"] = str(cwd)
        path.write_text(json.dumps(spec), encoding="utf-8")
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, out, err = self.main("--resume", self.run_dir().name, "--message", "go on", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_REFUSED, out + err)
        self.assertEqual(rec.calls, [])
        self.assertIn(word, err)

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_case_variant_cwd_refused(self):  # identity compare
        if not self._case_insensitive():
            self.skipTest(f"{self.root} is on a case-sensitive volume; a case variant is a different folder there")
        (self.root / ".ssh" / "keys").mkdir(parents=True)
        variant = self.root / ".SSH" / "KEYS"
        self._refused(variant, NEVER)
        home_variant = self.root.parent / self.root.name.upper()
        with mock.patch.object(dispatch, "in_git_work_tree", return_value=False):
            self._refused(home_variant, "home directory")

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_case_variant_cwd_refused_on_resume(self):
        if not self._case_insensitive():
            self.skipTest(f"{self.root} is on a case-sensitive volume")
        (self.root / ".codex").mkdir()
        self._resume_refused(self.root / ".CODEX", NEVER)

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_symlinked_secret_target_parent_refused(self):  # cwd holds the real target of ~/.config
        target = self.root / "dots" / "config"
        target.mkdir(parents=True)
        shutil.rmtree(self.root / ".config")  # the fake HOME holds the consent file there; this test needs ~/.config as a link
        (self.root / ".config").symlink_to(target)
        self._refused(self.root / "dots", "contains")
        (target / "sub").mkdir()
        self._refused(target / "sub", NEVER)  # inside the real target of ~/.config

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_symlinked_secret_target_parent_refused_on_resume(self):
        target = self.root / "dots" / "aws"
        target.mkdir(parents=True)
        (self.root / ".aws").symlink_to(target)
        self._resume_refused(self.root / "dots", "contains")

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_generic_dot_dir_and_library_refused(self):  # not in any list
        for name in (".kube", ".password-store", "Library"):
            with self.subTest(name=name):
                d = self.root / name / "x"
                d.mkdir(parents=True)
                self._refused(d, NEVER)

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_generic_dot_dir_refused_on_resume(self):
        d = self.root / ".kube" / "x"
        d.mkdir(parents=True)
        self._resume_refused(d, NEVER)

    def test_normal_folders_accepted(self):
        work = self.root / "work" / "x"
        work.mkdir(parents=True)
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        for cwd in (work, Path(outside.name)):
            with self.subTest(cwd=cwd):
                self.assertIs(dispatch.in_git_work_tree(cwd), False)
                self.assertIsNone(dispatch.broad_cwd(cwd))
                rc, out, _, rec = self.go("terra", self.ro_slots(CODEX_WRITE="no"), cwd=cwd)
                self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
                self.assertEqual(len(rec.calls), 1)

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_broad_cwd_on_resume_refused(self):
        rc, out, _, _ = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        secret = self.root / ".codex" / "sub"
        secret.mkdir(parents=True)
        path = self.run_dir() / "run.json"
        spec = json.loads(path.read_text(encoding="utf-8"))
        spec["cwd"] = str(secret)
        path.write_text(json.dumps(spec), encoding="utf-8")
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, out, err = self.main("--resume", self.run_dir().name, "--message", "go on", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_REFUSED, out + err)
        self.assertEqual(rec.calls, [])
        self.assertIn("a non-git dispatch never runs there", err)

    def _resume_read_only(self, model, slots):
        rc, out, _, _ = self.go(model, self.ro_slots(**slots), cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            rc, out, err = self.main("--resume", self.run_dir().name, "--message", "go", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out + err)
        self.assertIs(rec.calls[0]["kw"].get("read_only"), True)

    def test_resume_passes_read_only_claude(self):
        self._resume_read_only("haiku", {"PERMISSION_MODE": "plan"})

    def test_resume_passes_read_only_codex(self):
        self._resume_read_only("luna", {"CODEX_WRITE": "no"})

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_broker_child_skip_path(self):
        with mock.patch.object(dispatch, "_BROKER_SAFE_WRITES", True), mock.patch.object(dispatch, "_WORKER_ASK", "r1"):
            rc, out, err, rec = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out + err)
        self.assertEqual(self.spec()["snapshot"], "skipped")
        self.assertIs(rec.calls[0]["kw"].get("read_only"), True)
        self.assertEqual(json.loads((self.run_dir() / "trust.json").read_text(encoding="utf-8"))["snapshot"], "skipped")
        self.assertIn("Read, Glob and Grep and the ask_lead tool", rec.calls[0]["prompt"])  # L6


class ArgvTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)

    def test_claude_read_only_argv(self):
        argv = dispatch.claude_argv("haiku", "plan", allowed=["Read"], disallowed=["Bash"], read_only=True)
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "user")
        self.assertNotIn("--tools", dispatch.claude_argv("haiku", "plan"))

    def test_claude_read_only_argv_restricted(self):  # cwd read limit: CLI-enforced, not a prompt rule
        self.assertIn("--restricted", dispatch.claude_argv("haiku", "plan", read_only=True))
        self.assertIn("--restricted", dispatch.claude_argv("haiku", "plan", resume="sid", read_only=True))
        self.assertNotIn("--restricted", dispatch.claude_argv("haiku", "plan"))  # git path unchanged
        self.assertNotIn("--restricted", dispatch.claude_argv("haiku", "plan", resume="sid"))

    def test_claude_launch_read_only_restricted_new_and_resume(self):
        for resume in (None, "sid"):
            with self.subTest(resume=resume):
                seen = {}
                with mock.patch.object(dispatch, "caller_sandbox", return_value=None), \
                        mock.patch.object(dispatch.subprocess, "Popen", side_effect=lambda argv, **k: seen.setdefault("argv", argv)), \
                        mock.patch.object(dispatch, "_stream_run", return_value=(0, "", "")):
                    dispatch.launch("claude", "haiku", None, self.tmp, "hi", self.tmp, "plan", resume=resume,
                                    read_only=True, allowed_tools=["Read"], disallowed_tools=["Bash"])
                self.assertIn("--restricted", seen["argv"])
                if resume:
                    self.assertEqual(seen["argv"][seen["argv"].index("--resume") + 1], "sid")
        self.assertNotIn("--restricted", self._launch("claude", "haiku", False))

    def _launch(self, kind, model, read_only):
        """The real launch(); only the process start (Claude) or run_codex (Codex) and install lookups are faked."""
        with mock.patch.object(dispatch, "caller_sandbox", return_value=None):
            if kind == "claude":
                seen = {}
                with mock.patch.object(dispatch.subprocess, "Popen", side_effect=lambda argv, **k: seen.setdefault("argv", argv)), \
                        mock.patch.object(dispatch, "_stream_run", return_value=(0, "", "")):
                    dispatch.launch("claude", model, None, self.tmp, "hi", self.tmp, "plan", read_only=read_only,
                                    allowed_tools=["Read"], disallowed_tools=["Bash"])
                return seen["argv"]
            from agents_inc.install import cli, receipt, runtime
            fake = mock.Mock(return_value=0)
            with mock.patch.object(cli, "_paths"), mock.patch.object(cli, "_efforts", return_value={}), \
                    mock.patch.object(receipt.InstallReceipt, "load"), mock.patch.object(runtime, "run_codex", fake):
                dispatch.launch("codex", model, None, self.tmp, "hi", self.tmp, read_only=read_only)
            return fake.call_args.kwargs

    def _settings_values(self, argv):
        return [argv[i + 1] for i, a in enumerate(argv) if a == "--settings"]

    def test_read_only_launch_one_settings_with_secret_denies(self):
        for resume in (None, "sid"):
            for broker in (False, True):
                with self.subTest(resume=resume, broker=broker):
                    seen = {}
                    where = "SANDBOX_RUNTIME x" if broker else None
                    with mock.patch.object(dispatch, "caller_sandbox", return_value=where), \
                            mock.patch.object(dispatch, "api_reachable", return_value=True), \
                            mock.patch.object(dispatch.subprocess, "Popen", side_effect=lambda argv, **k: seen.setdefault("argv", argv)), \
                            mock.patch.object(dispatch, "_stream_run", return_value=(0, "", "")):
                        dispatch.launch("claude", "haiku", None, self.tmp, "hi", self.tmp, "plan", resume=resume,
                                        read_only=True, allowed_tools=["Read"], disallowed_tools=["Bash"])
                    values = self._settings_values(seen["argv"])
                    self.assertEqual(len(values), 1)
                    parsed = json.loads(values[0])
                    deny = parsed["permissions"]["deny"]
                    for g in dispatch.SECRET_READ_GLOBS:
                        self.assertIn(f"Read({g})", deny)
                    for g in ("**/.env", "**/.env.*", "**/*.env", "**/*.pem", "**/*.key", "**/id_rsa*", "**/id_ed25519*",
                              "**/.netrc", "**/.npmrc", "**/.pypirc", "**/credentials*", "**/*.p12", "**/*.pfx",
                              "**/.aws/**", "**/.ssh/**", "**/.gnupg/**"):
                        self.assertIn(g, dispatch.SECRET_READ_GLOBS)
                    if broker:  # the pre-existing WORKER_SETTINGS keys survive the merge
                        self.assertEqual(parsed["sandbox"], json.loads(dispatch.WORKER_SETTINGS)["sandbox"])

    def test_git_path_launch_has_no_secret_settings(self):
        argv = self._launch("claude", "haiku", False)
        self.assertEqual(self._settings_values(argv), [])

    def test_claude_launch_read_only_flags(self):  # F2
        argv = self._launch("claude", "haiku", True)
        for flag in ("--tools", "--setting-sources", "--strict-mcp-config"):
            self.assertIn(flag, argv)
        self.assertNotIn("--strict-mcp-config", self._launch("claude", "haiku", False))

    def test_codex_skipped_run_isolated_home(self):  # F1, F4
        for model in ("luna", "terra", "sol", "astra"):
            with self.subTest(model=model):
                kw = self._launch("codex", model, True)
                self.assertTrue(kw["isolate_home"])
                self.assertTrue(kw["no_extensions"])
                self.assertEqual(kw["extra_read"], ())
                kw = self._launch("codex", model, False)
                self.assertFalse(kw["isolate_home"])
                self.assertNotEqual(kw["extra_read"], ())

    def test_claude_resume_launch_read_only_flags(self):  # F2 on resume
        seen = {}
        with mock.patch.object(dispatch, "caller_sandbox", return_value=None), \
                mock.patch.object(dispatch.subprocess, "Popen", side_effect=lambda argv, **k: seen.setdefault("argv", argv)), \
                mock.patch.object(dispatch, "_stream_run", return_value=(0, "", "")):
            dispatch.launch("claude", "haiku", None, self.tmp, "hi", self.tmp, "plan", resume="s1", read_only=True,
                            allowed_tools=["Read"], disallowed_tools=["Bash"])
        argv = seen["argv"]
        self.assertIn("--resume", argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Glob,Grep")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "user")
        self.assertIn("--strict-mcp-config", argv)

    def test_codex_resume_read_only_kwargs(self):
        from agents_inc.install import cli, receipt, runtime
        fake = mock.Mock(return_value=0)
        with mock.patch.object(dispatch, "caller_sandbox", return_value=None), mock.patch.object(cli, "_paths"), \
                mock.patch.object(cli, "_efforts", return_value={}), mock.patch.object(receipt.InstallReceipt, "load"), \
                mock.patch.object(runtime, "run_codex", fake):
            dispatch.launch("codex", "luna", None, self.tmp, "hi", self.tmp, resume="t1", read_only=True)
        kw = fake.call_args.kwargs
        self.assertEqual((kw["resume_thread"], kw["isolate_home"], kw["no_extensions"], kw["extra_read"]),
                         ("t1", True, True, ()))

    def _run_codex_argv(self, model, resume=None, no_extensions=True):
        """The real run_codex; only the isolated home and the process start below it are faked (no real ~/.codex)."""
        from agents_inc.install import runtime
        exe = self.tmp / "codex"
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
        home = self.tmp / "iso"
        home.mkdir(exist_ok=True)
        proc = mock.Mock(stdout="", stderr="", returncode=0)
        with mock.patch.object(runtime, "lead_codex_home", return_value=home), \
                mock.patch.object(runtime, "load_model_map", return_value={model: "gpt-x"}), \
                mock.patch.object(runtime.subprocess, "run", return_value=proc) as run, \
                mock.patch("sys.stderr", new_callable=io.StringIO):
            runtime.run_codex(model, "low", self.tmp, io.StringIO("hi"), mock.Mock(codex_path=str(exe)),
                              {"gpt-x": ["low"]}, env={}, isolate_home=True, no_extensions=no_extensions,
                              resume_thread=resume)
        return [c.args[0] for c in run.call_args_list if c.args and c.args[0] and c.args[0][0] == str(exe)][0]

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_run_codex_no_extensions_plumbing(self):  # F1: through run_codex into both argv builders
        for resume in (None, "t1"):
            with self.subTest(resume=resume):
                argv = self._run_codex_argv("terra", resume)
                for f in ("plugins", "apps", "multi_agent", "image_generation"):
                    self.assertIn(f"features.{f}=false", argv)
                self.assertNotIn("features.plugins=false", self._run_codex_argv("terra", resume, no_extensions=False))

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_codex_argv_extensions_off_with_tools(self):  # F1
        from agents_inc.install import runtime
        argv = runtime.build_codex_argv(self.tmp / "codex", "gpt-x", "low", self.tmp, {"gpt-x": ["low"]}, {}, tools=True,
                                        no_extensions=True)
        for f in ("plugins", "apps", "multi_agent"):
            self.assertIn(f"features.{f}=false", argv)


class UnitTest(unittest.TestCase):
    def test_in_git_work_tree(self):  # F5
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            self.assertIsNone(dispatch.in_git_work_tree(tmp / "missing"))  # git -C on a missing dir: not a clear answer
            plain = tmp / "plain"
            plain.mkdir()
            self.assertIs(dispatch.in_git_work_tree(plain), False)
            repo = tmp / "repo"
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            with mock.patch.dict(os.environ, {"GIT_DIR": str(tmp / "nowhere"), "GIT_CEILING_DIRECTORIES": str(tmp)}):
                self.assertIs(dispatch.in_git_work_tree(repo), True)
                self.assertIs(dispatch.in_git_work_tree(plain), False)
            git_env = {"GIT_DIR": str(repo / ".git"), "GIT_WORK_TREE": str(plain)}  # plain is that repo's work tree
            with mock.patch.dict(os.environ, git_env):  # L3: an exported bare-dotfiles style pair keeps the base path
                self.assertIs(dispatch.in_git_work_tree(plain), True)
            with mock.patch.dict(os.environ, {"LC_ALL": "de_DE.UTF-8", "LANG": "de_DE.UTF-8", "LANGUAGE": "de"}):  # L1
                self.assertIs(dispatch.in_git_work_tree(plain), False)
                with mock.patch.object(dispatch.subprocess, "run", wraps=subprocess.run) as run:
                    dispatch.in_git_work_tree(plain)
                env = run.call_args.kwargs["env"]
                self.assertEqual(env["LC_ALL"], "C")
                self.assertNotIn("LANGUAGE", env)
            with mock.patch.object(dispatch.subprocess, "run", side_effect=FileNotFoundError("git")):
                self.assertIsNone(dispatch.in_git_work_tree(plain))
            dubious = mock.Mock(returncode=128, stdout="", stderr="fatal: detected dubious ownership in repository")
            with mock.patch.object(dispatch.subprocess, "run", return_value=dubious):
                self.assertIsNone(dispatch.in_git_work_tree(plain))

    def test_broken_gitfile_is_not_non_git(self):  # 7: base path, capture fails as before
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve() / "w"
            (work / "sub").mkdir(parents=True)
            (work / ".git").write_text("gitdir: /nonexistent/agents-inc-test/gitdir\n", encoding="utf-8")
            self.assertIsNone(dispatch.in_git_work_tree(work))
            self.assertIsNone(dispatch.in_git_work_tree(work / "sub"))

    def test_codex_auth_hint_only_on_skip_path(self):  # L7
        err = FileNotFoundError("WB_CODEX_AUTH_MISSING: x not found; log in to Codex first")
        for read_only in (True, False):
            with self.subTest(read_only=read_only), self.assertRaises(FileNotFoundError) as ctx:
                with dispatch._auth_hint(read_only):
                    raise err
            self.assertEqual("file-based Codex login" in str(ctx.exception), read_only)
            self.assertIn("log in to Codex first", str(ctx.exception))

    def test_grants_section_read_only_drops_bash_line(self):  # F6
        text = dispatch.grants_section(["Read"], ["Bash"], [], "plan", read_only=True)
        self.assertNotIn("One plain command per Bash call", text)

    def test_write_capability_table(self):
        wc = dispatch.write_capability
        self.assertIsNone(wc("codex", {"codex_write": False}))
        self.assertIsNotNone(wc("codex", {"codex_write": True}))
        self.assertIsNotNone(wc("codex", {}))
        self.assertIsNone(wc("claude", {"permission_mode": "plan"}))
        self.assertIsNotNone(wc("claude", {"permission_mode": "bypassPermissions"}))
        self.assertIsNotNone(wc("claude", {"permission_mode": "plan"}, check_grants=True))  # no recorded grants
        self.assertIsNone(wc("free", {}))
        self.assertIsNotNone(wc("free", {"gate_commands": [{"argv": ["true"]}]}))
        self.assertIsNotNone(wc("codex", {"codex_write": False, "lead_dir": "/x"}))
        self.assertIsNotNone(wc(None, {}))

    def test_strip_leaves_no_placeholder(self):
        text = dispatch.strip_snapshot_skipped(
            "PRE: snapshot <snapshot>; verify with `python3 x/pre_dispatch_snapshot.py verify <snapshot>`\n"
            "FAIL: `grep a b` or `python3 skills/workerbee/scripts/pre_dispatch_snapshot.py verify <snapshot>`\n")
        self.assertNotIn("<snapshot>", text)
        self.assertNotIn("pre_dispatch_snapshot", text)
        self.assertIn("`grep a b`", text)


class ReviewFixesTest(NonGitBase):
    def _skipped_run(self):
        rc, out, _, _ = self.go("haiku", self.ro_slots(PERMISSION_MODE="plan"), cwd=self.plain)
        self.assertEqual(rc, dispatch.EXIT_UNVERIFIED, out)

    def test_resume_asks_git_once(self):  # a cwd that turns into a git tree between two asks must not drop the flags
        self._skipped_run()
        answers = []

        def flaky(cwd):
            answers.append(1)
            return False if len(answers) == 1 else True

        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec), \
                mock.patch.object(dispatch, "in_git_work_tree", side_effect=flaky):
            self.main("--resume", self.run_dir().name, "--message", "go", "--run-dir", str(self.runs))
        self.assertEqual(len(rec.calls), 1)
        self.assertIs(rec.calls[0]["kw"].get("read_only"), True)

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_launch_rechecks_broad_cwd(self):
        home_sub = self.root / ".ssh" / "x"
        home_sub.mkdir(parents=True)
        for kind in ("claude", "codex"):
            with self.subTest(kind=kind), mock.patch.object(dispatch, "caller_sandbox", return_value=None), \
                    mock.patch.object(dispatch.subprocess, "Popen") as popen, \
                    mock.patch("agents_inc.install.runtime.run_codex") as run_codex:
                with self.assertRaises(RuntimeError) as cm:
                    dispatch.launch(kind, "haiku", None, home_sub, "hi", self.root, "plan", read_only=True)
                self.assertIn("refused-non-git", str(cm.exception))
                popen.assert_not_called()
                run_codex.assert_not_called()

    def test_launch_rechecks_broad_cwd_on_resume(self):
        self._skipped_run()
        # the resume gate's own broad_cwd call passes; the one inside launch then fires
        with mock.patch.object(dispatch, "broad_cwd", side_effect=[None, "inside .ssh"]), \
                mock.patch.object(dispatch, "caller_sandbox", return_value=None), \
                mock.patch.object(dispatch, "_stream_run") as stream:
            try:
                rc, out, err = self.main("--resume", self.run_dir().name, "--message", "go", "--run-dir", str(self.runs))
            except RuntimeError as exc:
                self.assertIn("refused-non-git", str(exc))
            else:
                self.assertNotEqual(rc, dispatch.EXIT_OK, out + err)
        stream.assert_not_called()  # no delegate process started

    def test_skipped_resume_with_unclear_git_answer_refused(self):
        self._skipped_run()
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec), \
                mock.patch.object(dispatch, "in_git_work_tree", return_value=None):
            rc, _, err = self.main("--resume", self.run_dir().name, "--message", "go", "--run-dir", str(self.runs))
        self.assertEqual(rc, dispatch.EXIT_REFUSED)
        self.assertEqual(rec.calls, [])
        self.assertIn("refused-non-git", err)

    def test_resume_trusts_record_skip_when_run_json_edited(self):
        self._skipped_run()
        path = self.run_dir() / "run.json"
        spec = json.loads(path.read_text(encoding="utf-8"))
        spec["snapshot"] = "deadbeef"
        path.write_text(json.dumps(spec), encoding="utf-8")
        rec = Recorder()
        with mock.patch.object(dispatch, "launch", side_effect=rec):
            self.main("--resume", self.run_dir().name, "--message", "go", "--run-dir", str(self.runs))
        self.assertEqual(len(rec.calls), 1, rec.calls)
        self.assertIs(rec.calls[0]["kw"].get("read_only"), True)

    def test_mount_point_refused_ordinary_and_volume_subfolders_allowed(self):
        vol = self.root / "disk"
        (vol / "sub").mkdir(parents=True)
        real = os.path.ismount
        with mock.patch.object(os.path, "ismount", side_effect=lambda p: os.path.realpath(p) == str(vol) or real(p)):
            self.assertIn("mount point", dispatch.broad_cwd(vol))
            self.assertIsNone(dispatch.broad_cwd(vol / "sub"))
        for rel in ("Documents/x", "Downloads/x", "work/x"):
            d = self.root / rel
            d.mkdir(parents=True)
            self.assertIsNone(dispatch.broad_cwd(d), rel)
        with tempfile.TemporaryDirectory() as t:
            self.assertIsNone(dispatch.broad_cwd(t))
        self.assertIsNone(dispatch.broad_cwd(Path(os.environ.get("TMPDIR", "/tmp")) / "nonexistent-x"))

    @unittest.skipUnless(os.path.isdir("/System/Volumes/Data"), "macOS only")
    def test_system_volumes_refused(self):
        self.assertIsNotNone(dispatch.broad_cwd("/System/Volumes/Data"))
        self.assertIsNotNone(dispatch.broad_cwd("/System/Volumes"))

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_account_home_and_env_home_both_protected(self):
        other = self.root / "acct"
        (other / ".kube" / "x").mkdir(parents=True)
        (self.root / ".kube" / "x").mkdir(parents=True)
        fake = mock.Mock(pw_dir=str(other))
        with mock.patch.object(dispatch.pwd, "getpwuid", return_value=fake):
            self.assertIn(NEVER, dispatch.broad_cwd(other / ".kube" / "x"))  # account home, $HOME elsewhere
            self.assertIn(NEVER, dispatch.broad_cwd(self.root / ".kube" / "x"))  # $HOME differs from account home
            self.assertIn("home directory", dispatch.broad_cwd(other))

    @unittest.skipIf(os.name == "nt", "dispatch pipeline requires POSIX paths and sandbox support")
    def test_symlinked_generic_dot_folder_target_refused(self):  # only the dot_entries scan catches this
        target = self.root / "dots" / "kube"
        (target / "sub").mkdir(parents=True)
        (self.root / ".kube").symlink_to(target)
        why = dispatch.broad_cwd(target / "sub")
        self.assertIn("real location of", why)

    def test_skip_verify_needs_trusted_record(self):
        self._skipped_run()
        spec = self.spec()
        run_dir = self.run_dir()
        ok = ({"snapshot": "skipped"}, run_dir)
        for record, expect in ((ok[0], "skipped"), ({"snapshot": "clean"}, "ERROR:skip-unconfirmed"),
                               (None, "ERROR:skip-unconfirmed")):
            with self.subTest(record=record), mock.patch.object(dispatch, "_trust_record", return_value=(record, run_dir)):
                rc, _, snap = dispatch._snapshot_verify(spec, run_dir)
                self.assertEqual(snap, expect)
                self.assertEqual(rc, 0 if expect == "skipped" else 1)

    def test_check_grants_allowed_and_denied_subsets(self):
        deny = list(dispatch.READ_ONLY_DENY)
        base = {"permission_mode": "plan", "allowed_tools": list(dispatch.READ_ONLY_TOOLS), "disallowed_tools": deny}
        wc = lambda **ch: dispatch.write_capability("claude", {**base, **ch}, check_grants=True)
        self.assertIsNone(wc())
        self.assertIsNone(wc(allowed_tools=["Read"]))  # a subset of the read-only set is fine
        self.assertIsNotNone(wc(allowed_tools=["Read", "Bash"]))  # allowed outside the read-only set
        self.assertIsNotNone(wc(allowed_tools=["Edit"]))
        self.assertIsNotNone(wc(disallowed_tools=[t for t in deny if t != "Edit"]))  # a write tool no longer denied
        self.assertIsNotNone(wc(disallowed_tools=None))

    def test_resume_refuses_forged_allowed_and_denied_grants(self):
        for field, value in (("allowed_tools", ["Read", "Bash"]), ("disallowed_tools", [])):
            with self.subTest(field=field):
                self.setUp()  # fresh run dir per case
                self._skipped_run()
                path = self.run_dir() / "run.json"
                spec = json.loads(path.read_text(encoding="utf-8"))
                spec[field] = value
                path.write_text(json.dumps(spec), encoding="utf-8")
                rec = Recorder()
                with mock.patch.object(dispatch, "launch", side_effect=rec):
                    rc, _, err = self.main("--resume", self.run_dir().name, "--message", "go", "--run-dir", str(self.runs))
                self.assertEqual(rc, dispatch.EXIT_REFUSED, err)
                self.assertEqual(rec.calls, [])

    def test_broker_profile_drops_snapshot_read_paths_when_read_only(self):
        for read_only in (True, False):
            with self.subTest(read_only=read_only):
                run_dir = self.root / f"broker{int(read_only)}"
                run_dir.mkdir()
                seen = {}

                def profile(cwd, home, tmpdir, deny, write_ok=(), read_ok=()):
                    seen["read_ok"] = [str(p) for p in read_ok]
                    return "(version 1)\n"

                with mock.patch.object(dispatch, "caller_sandbox", return_value=None), \
                        mock.patch.object(dispatch, "_BROKER_SAFE_WRITES", True), \
                        mock.patch.object(dispatch, "_WORKER_ASK", None), \
                        mock.patch.object(dispatch, "sandbox_available", return_value=True), \
                        mock.patch.object(dispatch, "claude_sandbox_profile", side_effect=profile), \
                        mock.patch.object(dispatch.subprocess, "Popen"), \
                        mock.patch.object(dispatch, "_stream_run", return_value=(0, "", "")):
                    dispatch.launch("claude", "haiku", None, self.plain, "hi", run_dir, "plan", read_only=read_only,
                                    allowed_tools=["Read"], disallowed_tools=["Bash"])
                names = [Path(p).name for p in seen["read_ok"]]
                if read_only:
                    self.assertEqual(names, [])
                else:
                    self.assertEqual(names, ["pre_dispatch_snapshot.py", "snapshot.json"])


if __name__ == "__main__":
    unittest.main()
