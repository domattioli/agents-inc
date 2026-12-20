import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import runtime


class ModelMapIsolationTest(unittest.TestCase):
    def test_unreadable_roster_stat_preserves_environment_override(self):
        with tempfile.TemporaryDirectory() as root:
            roster = Path(root) / "roster.json"
            stderr = io.StringIO()
            with mock.patch.object(Path, "stat", side_effect=PermissionError("private data")), \
                    contextlib.redirect_stderr(stderr):
                result = runtime.load_model_map(roster, {"AGENTS_INC_MODEL_MAP": '{"custom":"slug"}'})
        self.assertEqual(result, {**runtime.MODEL_ALIASES, "custom": "slug"})
        self.assertIn("unreadable roster", stderr.getvalue())
        self.assertNotIn("private data", stderr.getvalue())

    def test_unreadable_roster_read_is_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            roster = Path(root) / "roster.json"
            roster.write_text("{}", encoding="utf-8")
            with mock.patch.object(runtime, "_read_map", side_effect=PermissionError("denied")), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(runtime.load_model_map(roster, {}), runtime.MODEL_ALIASES)


if __name__ == "__main__":
    unittest.main()
