import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
RESOLVE = runpy.run_path(str(ROOT / "skills/speckit-pipeline/scripts/resolve_skill.py"))["resolve"]


class DiscoveryTests(unittest.TestCase):
    def test_configured_root_precedes_marketplace_and_missing_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            configured = home / "custom"
            first = configured / "speckit-plan/SKILL.md"
            plugin = home / ".claude/plugins/cache/vendor/plugin/1/skills/speckit-plan/SKILL.md"
            for path in (first, plugin):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture", encoding="utf-8")
            with patch.dict(os.environ, {"SPECKIT_SKILL_ROOTS": str(configured)}):
                self.assertEqual(RESOLVE("plan", home), first)
                first.unlink()
                self.assertEqual(RESOLVE("plan", home), plugin)
                self.assertIsNone(RESOLVE("not-a-phase", home))


if __name__ == "__main__":
    unittest.main()
