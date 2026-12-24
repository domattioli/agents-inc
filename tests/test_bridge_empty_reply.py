"""Bridge answers 502 when codex exits 0 but its reply file is blank or unreadable (issue #277).

Stubs subprocess.run so no real `codex` runs; drives the real handler over loopback.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "tests"))
import bridge  # noqa: E402
from test_bridge_thread_id import _FakeCompletedProcess, _skip_if_bind_refused  # noqa: E402

USAGE = {"input_tokens": 3, "output_tokens": 4}


def _stdout(thread_id="t-1"):
    return "\n".join([
        json.dumps({"type": "thread.started", "thread_id": thread_id}),
        json.dumps({"type": "turn.completed", "usage": USAGE}),
    ])


def _runner(contents, returncodes=(0,), calls=None):
    """contents: str to write, None to delete the file, or "unreadable" for undecodable bytes.
    One entry per call in returncodes; the last repeats."""

    calls = [] if calls is None else calls

    def run(cmd, input=None, capture_output=None, text=None, timeout=None, cwd=None):
        n = len(calls)
        calls.append(cmd)
        code = returncodes[min(n, len(returncodes) - 1)]
        out = cmd[cmd.index("-o") + 1]
        if code != 0:
            return _FakeCompletedProcess(stdout=_stdout(), stderr="boom", returncode=code)
        if contents is None:
            os.unlink(out)
        elif contents == "unreadable":
            with open(out, "wb") as handle:
                handle.write(b"\xff\xfe\xfa")
        else:
            with open(out, "w", encoding="utf-8") as handle:
                handle.write(contents)
        return _FakeCompletedProcess(stdout=_stdout(), returncode=0)

    return run


class EmptyReplyTest(unittest.TestCase):
    def setUp(self) -> None:
        _skip_if_bind_refused()
        self.server = bridge.CodexBridgeServer(("127.0.0.1", 0), bridge.CodexBridgeHandler)
        self.port = self.server.server_address[1]
        import threading
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        env = mock.patch.dict(os.environ, {"CODEX_BRIDGE_TOKEN": "tok"})
        env.start()
        self.addCleanup(env.stop)
        for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY"):
            os.environ.pop(name, None)  # the stubs take no env=, which the bridge passes when a key is set
        led =mock.patch.object(bridge, "append_usage_ledger")
        self.ledger = led.start()
        self.addCleanup(led.stop)

    def post(self, runner, **body):
        body.setdefault("prompt", "hi")
        with mock.patch.object(bridge.subprocess, "run", runner):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            conn.request("POST", "/prompt", json.dumps(body), {"X-Auth-Token": "tok", "Content-Type": "application/json"})
            resp = conn.getresponse()
            data = json.loads(resp.read())
            conn.close()
        return resp.status, data

    def test_normal_reply_is_200(self):
        status, data = self.post(_runner("hello"))
        self.assertEqual(status, 200)
        self.assertEqual(data["response"], "hello")
        self.ledger.assert_called_once()

    def test_blank_and_whitespace_give_502_empty_reply(self):
        for text in ("", "  \n\t "):
            self.ledger.reset_mock()
            status, data = self.post(_runner(text))
            self.assertEqual(status, 502, text)
            self.assertEqual(data["error"], "empty-reply")
            self.assertEqual(data["thread_id"], "t-1")
            self.assertEqual(data["usage"], USAGE)
            self.ledger.assert_called_once()

    def test_missing_and_undecodable_give_502_reply_unreadable(self):
        for contents in (None, "unreadable"):
            with self.subTest(contents=contents):
                self.ledger.reset_mock()
                status, data = self.post(_runner(contents))
                self.assertEqual(status, 502, contents)
                self.assertEqual(data["error"], "reply-unreadable")
                self.assertEqual(data["usage"], USAGE)
                self.ledger.assert_called_once()

    def test_non_ascii_utf8_reply_survives_a_cp1252_locale(self):
        real_open = open

        def cp1252_default_open(file, mode="r", *args, **kw):  # what a bare open() does on Windows
            if "b" not in mode and kw.get("encoding") is None and not args[1:2]:
                kw["encoding"] = "cp1252"
            return real_open(file, mode, *args, **kw)

        text = "na\u00efve \u2014 \u65e5\u672c"
        with mock.patch.object(bridge, "open", cp1252_default_open, create=True):
            status, data = self.post(_runner(text))
        self.assertEqual(status, 200)
        self.assertEqual(data["response"], text)

    def test_isolated_blank_reply_is_502(self):
        status, data = self.post(_runner(""), fresh=True)
        self.assertEqual(status, 502)
        self.assertEqual(data["error"], "empty-reply")
        self.assertIsNone(self.server.thread_id)

    def test_retry_path_blank_and_unreadable(self):
        for contents, error in (("  ", "empty-reply"), (None, "reply-unreadable")):
            self.ledger.reset_mock()
            self.server.thread_id = "old"
            calls = []
            status, data = self.post(_runner(contents, returncodes=(1, 0), calls=calls))
            self.assertEqual(len(calls), 2)
            self.assertIn("resume", calls[0])
            self.assertNotIn("resume", calls[1])
            self.assertEqual(status, 502)
            self.assertEqual(data["error"], error)
            self.assertEqual(data["thread_id"], "t-1")
            self.assertEqual(data["usage"], USAGE)
            self.ledger.assert_called_once()

    def test_retry_path_good_reply_is_200(self):
        self.server.thread_id = "old"
        status, data = self.post(_runner("ok", returncodes=(1, 0)))
        self.assertEqual(status, 200)
        self.assertTrue(data["session_restarted"])
        self.assertEqual(data["response"], "ok")

    def test_nonzero_exit_unchanged(self):
        status, data = self.post(_runner("", returncodes=(1,)))
        self.assertEqual(status, 502)
        self.assertEqual(data["error"], "codex exited 1")
        self.assertEqual(data["stderr"], "boom")
        self.ledger.assert_not_called()


class UsageBeforeWriteTest(unittest.TestCase):
    """The usage row is recorded before headers and body, and a ledger failure never stops the reply."""

    def _handler(self, wfile_raises=True):
        handler = mock.Mock()
        handler.wfile.write.side_effect = BrokenPipeError if wfile_raises else None
        return handler

    def _reply(self, tmp_text="ok"):
        import tempfile
        f = tempfile.NamedTemporaryFile("w", delete=False, encoding="utf-8")
        f.write(tmp_text)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_disconnecting_caller_still_leaves_the_usage_row(self):
        for text in ("ok", ""):
            handler = self._handler()
            with mock.patch.object(bridge, "append_usage_ledger") as ledger, \
                    mock.patch.object(bridge, "resolve_actual_model", return_value="m"):
                with self.assertRaises(BrokenPipeError):
                    bridge.CodexBridgeHandler.send_reply(handler, self._reply(text), "t", USAGE, "m")
            ledger.assert_called_once_with("m", 3, 4)

    def test_ledger_failure_does_not_stop_the_reply(self):
        handler = self._handler(wfile_raises=False)
        with mock.patch.object(bridge, "append_usage_ledger", side_effect=OSError("disk")), \
                mock.patch.object(bridge, "resolve_actual_model", return_value="m"):
            bridge.CodexBridgeHandler.send_reply(handler, self._reply(), "t", USAGE, "m")
        handler.send_response.assert_called_once_with(200)
        handler.wfile.write.assert_called_once()


if __name__ == "__main__":
    unittest.main()
