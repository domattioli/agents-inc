"""Claude 5H cells when Claude Code omits rate_limits.five_hour."""
import datetime
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
ANSI = re.compile(r"\x1b\[[0-9;]*m")


@unittest.skipIf(os.name == "nt", "bash status line cannot run on Windows")
class CollectorWindowTest(unittest.TestCase):
    def _h5(self, ages, reset_in=None):
        """Run the collector over rows aged `ages` seconds (100, 1000, ... tokens); return claude_h5 tokens."""
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
            db = home / "usage.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("create table usage(uid,ts,day,backend,model,input_tokens,output_tokens,cache_read,cache_write,reasoning)")
                for n, age in enumerate(ages):
                    ts = now - datetime.timedelta(seconds=age)
                    conn.execute("insert into usage values(?,?,?,'claude','claude-haiku-4-5',?,0,0,0,0)",
                                 (f"u{n}", ts.isoformat(), ts.astimezone().date().isoformat(), 100 * 10 ** n))
                conn.commit()
            out = home / "out.json"
            args = [sys.executable, str(ROOT / "scripts/statusline.d/collect_usage.py"), "--usage-db", str(db), "--out", str(out), "--force"]
            if reset_in is not None:
                args += ["--claude-h5-resets-at", str(int(now.timestamp()) + reset_in)]
            subprocess.run(args, env={**os.environ, "HOME": tmp}, check=True, capture_output=True)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["claude_h5"]["tokens"], data["provider_windows"]["claude"]["h5"]["tokens"])
            return data["claude_h5"]["tokens"]

    def test_no_reset_counts_rolling_five_hours(self):
        self.assertEqual(self._h5([3600, 6 * 3600]), 100)

    def test_past_reset_counts_rolling_five_hours(self):
        self.assertEqual(self._h5([3600, 6 * 3600], reset_in=-600), 100)

    def test_live_reset_starts_five_hours_before_it(self):
        # reset in 4.5 h: the window began 30 min ago, so the 1 h old call is outside it
        self.assertEqual(self._h5([600, 3600], reset_in=16200), 100)


@unittest.skipIf(os.name == "nt" or not shutil.which("jq"), "needs bash and jq")
class RenderLabelTest(unittest.TestCase):
    def _cell(self, **windows):
        """CLAUDE cell of the Σ row, rendered in a fresh HOME."""
        limits = {k: {"used_percentage": v, "resets_at": int(time.time()) + 3600} for k, v in windows.items()}
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "HOME": tmp, "NO_COLOR": "1", "LC_ALL": "C.UTF-8"}
            for key in ("COLUMNS", "AGENTS_INC_STATUSLINE_SECTIONS", "AGENTS_INC_STATUSLINE_CONFIG"):
                env.pop(key, None)
            payload = {"cwd": tmp, "session_id": "sid", "rate_limits": limits}
            out = subprocess.run(["bash", str(ROOT / "scripts/statusline.sh")], input=json.dumps(payload), env=env,
                                 check=True, capture_output=True, text=True, encoding="utf-8").stdout
        cell = ANSI.sub("", out).splitlines()[5].split("│")[1]
        self.assertIn("Σ", cell)
        return cell

    def test_missing_five_hour_shows_na_at_same_width(self):
        cell, valid = self._cell(seven_day=40), self._cell(five_hour=40, seven_day=40)
        self.assertIn("n/a", cell[:13])
        self.assertIn("—", cell[:13])
        self.assertEqual(len(cell), len(valid))

    def test_present_five_hour_keeps_label(self):
        for pct in (40, 0):
            name = self._cell(five_hour=pct, seven_day=40)[:13]
            self.assertIn("5H", name)
            self.assertNotIn("n/a", name)

    def test_both_missing_is_unchanged(self):
        self.assertNotIn("n/a", self._cell())

    def test_lock_wins_over_na(self):
        name = self._cell(seven_day=100)[:13]
        self.assertIn("LOCK", name)
        self.assertNotIn("n/a", name)


if __name__ == "__main__":
    unittest.main()
