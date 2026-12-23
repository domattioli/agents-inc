"""Receipt stays correct after a failed repair (W2 #1) and after rollback (W2 #2)."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
os.environ.setdefault("AGENTS_INC_NO_UPDATE_CHECK", "1")  # no PyPI request from tests

ROOT = Path(__file__).resolve().parent.parent


def _rmtree(path):
    def onerror(func, p, _):
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        func(p)
    for dirpath, dirnames, _ in os.walk(path):
        for d in dirnames:
            os.chmod(os.path.join(dirpath, d), 0o700)
    shutil.rmtree(path, onerror=onerror)


@unittest.skipIf(os.name == "nt", 'install flow needs symlinks, bash hooks and POSIX path forms unavailable on the Windows runner (out of scope for #138)')
class TestInstallReceiptRegressions(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.src = self.home / "src"
        for item in ("agents_inc", "skills/workerbee", "skills/codex-bridge"):
            shutil.copytree(ROOT / item, self.src / item, ignore=shutil.ignore_patterns("__pycache__", "*.bak"))
        self.receipt = self.home / ".config/agents-inc/install.json"

    def tearDown(self):
        _rmtree(self.home)

    def _cli(self, *argv):
        env = dict(os.environ, HOME=str(self.home), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, "-m", "agents_inc.install.cli", *argv],
                              cwd=self.home, env=env, capture_output=True, text=True, encoding="utf-8")

    def _install(self, command="install"):
        return self._cli(command, "--source", str(self.src), "--without-codex", "--no-host-wiring")

    def _touch_source(self, tag):
        with open(self.src / "agents_inc" / "__init__.py", "a", encoding="utf-8") as fh:
            fh.write(f"# {tag}\n")

    def test_failed_repair_keeps_receipt(self):
        self.assertEqual(self._install().returncode, 0)
        before = json.loads(self.receipt.read_text(encoding="utf-8"))
        marker = self.home / ".local/state/agents-inc/source-checkout"
        marker.unlink()
        marker.mkdir()  # makes the source-checkout write fail inside repair
        self._touch_source("change")
        r = self._install("repair")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.receipt.is_file(), r.stderr)
        self.assertEqual(json.loads(self.receipt.read_text(encoding="utf-8"))["release_hash"], before["release_hash"])

    def test_rollback_updates_release_hash(self):
        self.assertEqual(self._install().returncode, 0)
        first = json.loads(self.receipt.read_text(encoding="utf-8"))["release_hash"]
        self._touch_source("change")
        self.assertEqual(self._install("repair").returncode, 0)
        self.assertNotEqual(json.loads(self.receipt.read_text(encoding="utf-8"))["release_hash"], first)
        r = self._cli("rollback")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(self.receipt.read_text(encoding="utf-8"))["release_hash"], first)
        doctor = self._cli("doctor")
        self.assertNotIn("WB_RELEASE_UNTRUSTED", doctor.stdout)

    def test_uninstall_removes_current_link_and_release(self):
        # Docker stress 2026-10-23: uninstall left `current` and the release tree, so doctor said
        # WB_RELEASE_UNTRUSTED WB_NOT_INSTALLED and a reinstall inherited a predecessor equal to itself.
        self.assertEqual(self._install().returncode, 0)
        share = self.home / ".local/share/agents-inc"
        self.assertTrue((share / "current").is_symlink())
        r = self._cli("uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.receipt.exists())
        self.assertFalse((share / "current").is_symlink() or (share / "current").exists())
        self.assertFalse((share / "releases").exists(), list(share.rglob("*")) if share.exists() else [])
        doctor = self._cli("doctor")
        self.assertIn("WB_NOT_INSTALLED", doctor.stdout + doctor.stderr)
        self.assertNotIn("WB_RELEASE_UNTRUSTED", doctor.stdout + doctor.stderr)
        self.assertEqual(self._install().returncode, 0)
        self.assertIsNone(json.loads(self.receipt.read_text(encoding="utf-8"))["prior_release"])

    def test_rollback_refuses_when_predecessor_is_the_current_release(self):
        self.assertEqual(self._install().returncode, 0)
        self.assertEqual(self._install("repair").returncode, 0)  # same source, same hash
        receipt = json.loads(self.receipt.read_text(encoding="utf-8"))
        self.assertEqual(Path(receipt["prior_release"]).name, receipt["release_hash"])
        r = self._cli("rollback")
        self.assertEqual(r.returncode, 1)
        self.assertIn("nothing to roll back", r.stderr)
        self.assertEqual(json.loads(self.receipt.read_text(encoding="utf-8"))["release_hash"], receipt["release_hash"])

    def test_second_repair_of_a_release_keeps_the_older_one_for_rollback(self):
        self.assertEqual(self._install().returncode, 0)
        first = self.receipt.read_bytes()
        self._touch_source("change")
        for _ in range(2): self.assertEqual(self._install("repair").returncode, 0)
        r = self._cli("rollback")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt.read_bytes(), first)
        self.assertNotIn("WB_RELEASE_UNTRUSTED", self._cli("doctor").stdout)

    def test_rollback_restores_prior_receipt_verbatim(self):
        self.assertEqual(self._install().returncode, 0)
        first = self.receipt.read_bytes()
        self._touch_source("change")
        self.assertEqual(self._install("repair").returncode, 0)
        # Change python_path in the live receipt: synthesis would carry this over.
        live = json.loads(self.receipt.read_text(encoding="utf-8")); live["python_path"] = "/usr/bin/other-python"
        self.receipt.write_text(json.dumps(live), encoding="utf-8")
        r = self._cli("rollback")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt.read_bytes(), first)

    def _links(self):
        return [self.home / d / "skills/codex-bridge" for d in (".claude", ".agents")]

    def _upgrade_from_two_skills(self):
        """An old release that still had codex-bridge as a skill, then this one."""
        skill = self.src / "skills/codex-bridge/SKILL.md"; skill.write_text("---\nname: codex-bridge\n---\n", encoding="utf-8")
        old = "import sys, agents_inc.install.discovery as d; d.NAMES, d.RETIRED_NAMES = ('workerbee', 'codex-bridge'), ()\nimport agents_inc.install.cli as c; sys.exit(c.main(sys.argv[1:]))"
        env = dict(os.environ, HOME=str(self.home), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-c", old, "install", "--source", str(self.src), "--without-codex", "--no-host-wiring"],
                           cwd=self.home, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        for link in self._links(): self.assertTrue(link.is_symlink())
        first = self.receipt.read_bytes(); skill.unlink()
        self.assertEqual(self._install("repair").returncode, 0)
        return first

    def test_upgrade_removes_the_retired_skill_and_rollback_brings_it_back(self):
        first = self._upgrade_from_two_skills()
        for link in self._links(): self.assertFalse(os.path.lexists(link))
        self.assertNotIn("codex-bridge", self.receipt.read_text(encoding="utf-8"))
        self.assertNotIn("WB_SKILL", self._cli("doctor").stdout)
        r = self._cli("rollback"); self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.receipt.read_bytes(), first)
        for link in self._links(): self.assertTrue((link / "SKILL.md").is_file())

    def test_rollback_without_the_saved_receipt_still_owns_the_link(self):
        self._upgrade_from_two_skills()
        (self.home / ".local/state/agents-inc/prior-receipt.json").unlink()
        r = self._cli("rollback"); self.assertEqual(r.returncode, 0, r.stderr)
        owned = {o["path"] for o in json.loads(self.receipt.read_text(encoding="utf-8"))["owned_paths"]}
        self.assertTrue({str(link) for link in self._links()} <= owned)

    def test_failed_rollback_changes_nothing(self):
        self._upgrade_from_two_skills()
        before, current = self.receipt.read_bytes(), os.readlink(self.home / ".local/share/agents-inc/current")
        env = dict(os.environ, HOME=str(self.home), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", AGENTS_INC_FAIL_AFTER="receipt")
        r = subprocess.run([sys.executable, "-m", "agents_inc.install.cli", "rollback"], cwd=self.home, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 1); self.assertIn("injected failure", r.stderr)
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(os.readlink(self.home / ".local/share/agents-inc/current"), current)
        for link in self._links(): self.assertFalse(os.path.lexists(link))

    def test_doctor_names_a_retired_link_that_is_left(self):
        self._upgrade_from_two_skills()
        self._links()[0].symlink_to(self.home / ".local/share/agents-inc/current/skills/codex-bridge")
        self.assertIn("WB_SKILL_RETIRED", self._cli("doctor").stdout)

    def test_verify_failure_rolls_back_install(self):
        self.assertEqual(self._install().returncode, 0)
        before = self.receipt.read_bytes()
        current = os.readlink(self.home / ".local/share/agents-inc/current")
        self._touch_source("change")
        code = ("import sys; from pathlib import Path; import agents_inc.install.cli as c\n"
                "def bad(p): raise RuntimeError('WB_INSTALL_UNVERIFIED: forced')\n"
                "c.verify_installed = bad\n"
                "sys.exit(c.main(['install','--source',sys.argv[1],'--without-codex','--no-host-wiring']))")
        env = dict(os.environ, HOME=str(self.home), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-c", code, str(self.src)], cwd=self.home, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.receipt.read_bytes(), before)
        self.assertEqual(os.readlink(self.home / ".local/share/agents-inc/current"), current)


if __name__ == "__main__":
    unittest.main()
