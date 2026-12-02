"""D98 amendment 2026-12-01: run, repair and install refuse inside a sandbox and print the operator command."""
import contextlib, io, os, tempfile, unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import cli
from agents_inc.install.paths import InstallPaths


class OperatorOnlyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.paths = InstallPaths.for_home(Path(tmp.name))
        env = mock.patch.dict(os.environ, {"SANDBOX_RUNTIME": "1"}); env.start(); self.addCleanup(env.stop)
        os.environ.pop("AGENTS_INC_ALLOW_SANDBOXED", None)

    def test_sandboxed_run_repair_install_refuse_with_operator_command(self):
        for argv in (["run", "--model", "gpt-5", "--cwd", "."], ["repair", "--yes"], ["install", "--yes"]):
            with self.subTest(argv=argv), mock.patch.object(cli, "_paths", return_value=self.paths):
                err = io.StringIO()
                with contextlib.redirect_stderr(err): code = cli.main(argv)
                self.assertEqual(code, 69)
                text = err.getvalue()
                self.assertIn("agents-inc run, repair and install are run by the operator in a terminal", text)
                self.assertIn("Ask the operator to run: agents-inc " + " ".join(argv), text)

    def test_unsandboxed_is_not_refused(self):
        os.environ.pop("SANDBOX_RUNTIME"); os.environ.pop("CODEX_SANDBOX", None)
        with mock.patch.object(cli, "_paths", return_value=self.paths), mock.patch.object(cli, "install", return_value=0), \
             mock.patch.object(cli, "_install_defaults"):
            self.assertEqual(cli.main(["install", "--yes"]), 0)


if __name__ == "__main__":
    unittest.main()
