"""gask.sh, mask.sh, oask.sh and ask.sh take a prompt over 128 KB, the Linux limit for one variable or argument.
free_launch.FREE_MODELS allows up to 200000 characters of input, so a dispatch can send one that large.
The prompt and the API key must not land in a file on the way."""
import json
import os
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "codex-bridge" / "scripts"
LARGE = "first line\r\n" + "é" * 100_000 + "\nlast line"  # 200 KB; the line ends must survive too
KEY = "test-key-" + "k" * 30

# Saves the request body as curl would send it, lists the temporary files that hold the prompt or the key at that
# moment, then answers 200 with $FAKE_BODY or waits when $FAKE_HANG is set.
CURL = r'''#!/usr/bin/env bash
out=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -o) out="$2"; shift ;;
    -d|--data-binary) if [[ "$2" == @* ]]; then cat "${2#@}" > "$HOME/sent.json"; else printf '%s' "$2" > "$HOME/sent.json"; fi; shift ;;
  esac
  shift
done
grep -rlE "last line|$FAKE_KEY" "$TMPDIR" > "$HOME/files_with_input"
touch "$HOME/called"
[[ -z "${FAKE_HANG:-}" ]] || exec sleep 30
if [[ -n "$out" ]]; then printf '%s' "$FAKE_BODY" > "$out"; printf 200; else printf '%s\n200' "$FAKE_BODY"; fi
'''
# mask.sh sends with urllib, so a sitecustomize gives the same answers for it.
URLLIB = r'''
import io, os, subprocess, urllib.request

class _Response(io.BytesIO):
    def getcode(self): return 200

def _urlopen(request, timeout=None):
    with open(os.path.join(os.environ["HOME"], "body"), "wb") as handle:
        handle.write(request.data)
    subprocess.run(["curl", "-o", os.path.join(os.environ["HOME"], "reply"), "--data-binary",
                    "@" + os.path.join(os.environ["HOME"], "body")], stdout=subprocess.DEVNULL)
    return _Response(os.environ["FAKE_BODY"].encode())

urllib.request.urlopen = _urlopen
'''
CHAT_REPLY = {"choices": [{"message": {"content": "ok reply"}}]}
REPLIES = {"gask.sh": {"candidates": [{"content": {"parts": [{"text": "ok reply"}]}}]}, "mask.sh": CHAT_REPLY,
           "oask.sh": CHAT_REPLY, "ask.sh": {"response": "ok reply", "thread_id": "t"}}


def sent_prompt(script, body):
    if script == "gask.sh":
        return body["contents"][0]["parts"][0]["text"]
    return body["prompt"] if script == "ask.sh" else body["messages"][0]["content"]


@unittest.skipIf(os.name == "nt", "bash wrapper scripts cannot run on Windows")
class LargeInputTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.tmpdir = self.home / "tmp"
        for name in ("tmp", "bin", "shim", ".codex-bridge"):
            (self.home / name).mkdir()
        curl = self.home / "bin" / "curl"
        curl.write_text(CURL, encoding="utf-8")
        curl.chmod(0o755)
        (self.home / "shim" / "sitecustomize.py").write_text(URLLIB, encoding="utf-8")
        for name in ("gemini-key", "openrouter-key", "token"):
            (self.home / ".codex-bridge" / name).write_text(KEY, encoding="utf-8")

    def _env(self, script, **extra):
        keep = {k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY", "OPEN_ROUTER_API_KEY", "PROMPT")}
        return {**keep, "HOME": str(self.home), "TMPDIR": str(self.tmpdir), "PATH": f"{self.home / 'bin'}:{keep['PATH']}",
                "PYTHONPATH": str(self.home / "shim"), "MISTRAL_API_KEY": KEY, "FAKE_KEY": KEY,
                "MODEL": "vendor/model:free", "WORKERBEES_GOVERNANCE": "off", "FAKE_BODY": json.dumps(REPLIES[script]),
                **extra}

    def _run(self, script, *args, stdin=LARGE, **extra):
        r = subprocess.run(["bash", str(SCRIPTS / script), *args], input=stdin.encode(), env=self._env(script, **extra),
                           cwd=self.home, capture_output=True, timeout=60, check=False)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-2000:])
        self.assertIn(b"ok reply", r.stdout)
        self.assertEqual((self.home / "files_with_input").read_text(encoding="utf-8"), "")
        body = (self.home / "sent.json").read_text(encoding="utf-8")
        self.assertNotIn(KEY, body)
        return sent_prompt(script, json.loads(body))

    def test_large_prompt_arrives_whole_and_never_touches_a_file(self):
        for script in REPLIES:
            with self.subTest(script=script):
                prompt = self._run(script)
                self.assertEqual(prompt[:len(LARGE)], LARGE)

    def test_oask_with_a_large_file(self):
        big = self.home / "big.txt"
        big.write_text(LARGE, encoding="utf-8")
        content = self._run("oask.sh", "--file", str(big), "summarize this")
        self.assertTrue(content.startswith("summarize this"), content[:80])
        self.assertIn("é" * 100_000 + "\nlast line", content)

    def test_a_prompt_variable_from_the_caller_changes_nothing(self):
        for script in REPLIES:
            with self.subTest(script=script):
                self.assertEqual(self._run(script, PROMPT="from the caller")[:len(LARGE)], LARGE)

    def test_a_stopped_call_leaves_no_file_with_the_prompt_or_the_key(self):
        for script in REPLIES:
            for sig in (signal.SIGINT, signal.SIGTERM):
                with self.subTest(script=script, signal=sig.name):
                    called = self.home / "called"
                    called.unlink(missing_ok=True)
                    proc = subprocess.Popen(["bash", str(SCRIPTS / script)], stdin=subprocess.PIPE, start_new_session=True,
                                            env=self._env(script, FAKE_HANG="1"), cwd=self.home,
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    proc.stdin.write(LARGE.encode())
                    proc.stdin.close()
                    deadline = time.monotonic() + 30
                    while not called.exists() and proc.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.05)
                    self.assertTrue(called.exists(), "the call did not start")
                    os.killpg(proc.pid, sig)
                    self.assertNotEqual(proc.wait(timeout=30), 0)
                    held = [p.name for p in self.tmpdir.iterdir()
                            if any(text in p.read_text(encoding="utf-8", errors="replace") for text in ("last line", KEY))]
                    self.assertEqual(held, [])


if __name__ == "__main__":
    unittest.main()
