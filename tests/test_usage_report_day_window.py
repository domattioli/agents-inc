"""usage_report.sh --days N covers the same N days in every time zone of the machine."""
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "codex-bridge" / "scripts" / "usage_report.sh"


@unittest.skipIf(os.name == "nt", "bash script cannot run on Windows")
class DayWindowTest(unittest.TestCase):
    def test_one_day_holds_20_hours_ago_and_not_28_hours_ago(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            now = datetime.now(timezone.utc)
            ages = {"in-window": 20, "too-old": 28}
            usage = {"input_tokens": 1, "output_tokens": 1}
            delegated = home / ".codex-bridge" / "usage.jsonl"
            transcript = home / ".claude" / "projects" / "p" / "s.jsonl"
            for path in (delegated, transcript):
                path.parent.mkdir(parents=True)
            delegated.write_text("".join(
                json.dumps({"ts": (now - timedelta(hours=h)).isoformat(), "backend": "codex", "model": m, **usage}) + "\n"
                for m, h in ages.items()), encoding="utf-8")
            transcript.write_text("".join(
                json.dumps({"timestamp": (now - timedelta(hours=h)).isoformat(),
                            "message": {"id": m, "model": m, "usage": usage}}) + "\n"
                for m, h in ages.items()), encoding="utf-8")
            for zone in ("UTC0", "WEST8", "EAST-9"):  # POSIX names: 8 hours behind UTC, 9 hours ahead of UTC
                with self.subTest(zone=zone):
                    r = subprocess.run(["bash", str(SCRIPT), "--days", "1", "--json"], cwd=home, capture_output=True,
                                       env=dict(os.environ, HOME=tmp, TZ=zone), text=True, encoding="utf-8", timeout=60,
                                       check=False)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertTrue(r.stdout.startswith("{"), r.stdout)
                    self.assertEqual(sorted(json.loads(r.stdout)["usage_by_model"]),
                                     ["claude:in-window", "codex:in-window"])


if __name__ == "__main__":
    unittest.main()
