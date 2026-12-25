"""gask.sh, oask.sh, ask.sh and status.sh send their key as a header without showing it in the arguments of curl.
Every local user can read the arguments of a running program, and a model call can run for minutes."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "codex-bridge" / "scripts"
KEY = "test-key-" + "k" * 30

# Records its arguments and the headers as curl would send them (-H @FILE reads headers from FILE).
CURL = r'''#!/usr/bin/env bash
printf '%s\n' "$@" >> "$HOME/argv"
out=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -o) out="$2"; shift ;;
    -H) if [[ "$2" == @* ]]; then cat "${2#@}"; else printf '%s\n' "$2"; fi >> "$HOME/headers"; shift ;;
  esac
  shift
done
if [[ -n "$out" ]]; then printf '%s' "$FAKE_BODY" > "$out"; printf 200; else printf '%s\n200' "$FAKE_BODY"; fi
'''
CASES = {  # script: (header, reply)
    "gask.sh": ("x-goog-api-key: ", {"candidates": [{"content": {"parts": [{"text": "ok reply"}]}}]}),
    "oask.sh": ("Authorization: Bearer ", {"choices": [{"message": {"content": "ok reply"}}]}),
    "ask.sh": ("X-Auth-Token: ", {"response": "ok reply", "thread_id": "t"}),
    "status.sh": ("X-Auth-Token: ", {"thread_id": "t"}),
}


@unittest.skipIf(os.name == "nt", "bash wrapper scripts cannot run on Windows")
class KeyNotInArgvTest(unittest.TestCase):
    def test_key_is_sent_as_a_header_and_is_in_no_argument(self):
        for script, (header, reply) in CASES.items():
            with self.subTest(script=script), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                (home / "bin").mkdir()
                (home / "bin" / "curl").write_text(CURL, encoding="utf-8")
                (home / "bin" / "curl").chmod(0o755)
                state = home / ".codex-bridge"
                state.mkdir()
                for name in ("gemini-key", "openrouter-key", "token"):
                    (state / name).write_text(KEY, encoding="utf-8")
                (state / "state.json").write_text(json.dumps({"port": 1}), encoding="utf-8")
                keep = {k: v for k, v in os.environ.items() if k not in ("OPENROUTER_API_KEY", "OPEN_ROUTER_API_KEY")}
                env = {**keep, "HOME": tmp, "PATH": f"{home / 'bin'}:{keep['PATH']}", "MODEL": "vendor/model:free",
                       "WORKERBEES_GOVERNANCE": "off", "FAKE_BODY": json.dumps(reply)}
                r = subprocess.run(["bash", str(SCRIPTS / script)], input="hello", env=env, cwd=tmp, capture_output=True,
                                   text=True, encoding="utf-8", timeout=60, check=False)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(header + KEY, (home / "headers").read_text(encoding="utf-8").splitlines())
                self.assertNotIn(KEY, (home / "argv").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
