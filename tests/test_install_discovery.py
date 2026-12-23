import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install.discovery import install_skill_links, relink_skills, restore_skill_links
from agents_inc.install.paths import InstallPaths
from agents_inc.install.receipt import InstallReceipt, OwnedPath
from agents_inc.install.transaction import TransactionJournal


@unittest.skipIf(os.name == "nt", 'install flow needs symlinks, bash hooks and POSIX path forms unavailable on the Windows runner (out of scope for #138)')
class DiscoveryTest(unittest.TestCase):
    def test_installs_one_skill_for_both_hosts_and_restores_adoption(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw) / "home"; paths = InstallPaths.for_home(home); release = home / "release"
            for name in ("workerbee", "codex-bridge"):
                (release / "skills" / name).mkdir(parents=True)
            old = home / "old-workerbee"; old.mkdir(parents=True); paths.claude_skills.mkdir(parents=True)
            (paths.claude_skills / "workerbee").symlink_to(old)
            receipt = InstallReceipt("a" * 64, Path("/usr/bin/python3").absolute(), Path("/usr/bin/codex").absolute())
            receipt = install_skill_links(paths, release, receipt, adopt_existing_workerbee=True)
            for directory in (paths.claude_skills, paths.codex_skills):
                self.assertEqual([p.name for p in directory.iterdir()], ["workerbee"])
            restore_skill_links(paths, receipt)
            self.assertEqual((paths.claude_skills / "workerbee").resolve(), old.resolve())

    def test_foreign_collision_fails_closed(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw) / "home"; paths = InstallPaths.for_home(home); release = home / "release"
            (release / "skills" / "workerbee").mkdir(parents=True); (release / "skills" / "codex-bridge").mkdir(parents=True)
            (paths.codex_skills / "workerbee").mkdir(parents=True)
            receipt = InstallReceipt("a" * 64, Path("/usr/bin/python3").absolute(), Path("/usr/bin/codex").absolute())
            with self.assertRaisesRegex(RuntimeError, "WB_CONFIG_CONFLICT"):
                install_skill_links(paths, release, receipt)

    def test_restore_preserves_replaced_managed_link_and_unrelated_paths(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw) / "home"; paths = InstallPaths.for_home(home); release = home / "release"
            for name in ("workerbee", "codex-bridge"):
                (release / "skills" / name).mkdir(parents=True)
            receipt = InstallReceipt("a" * 64, Path("/usr/bin/python3").absolute(), Path("/usr/bin/codex").absolute())
            receipt = install_skill_links(paths, release, receipt)
            managed = paths.codex_skills / "workerbee"; managed.unlink(); managed.symlink_to("/replacement")
            unrelated = paths.codex_skills / "unrelated"; unrelated.mkdir()
            retained = restore_skill_links(paths, receipt)
            self.assertEqual(managed.readlink(), Path("/replacement"))
            self.assertTrue(unrelated.is_dir())
            self.assertIn(managed, retained)


@unittest.skipIf(os.name == "nt", "install flow needs symlinks (out of scope for #138)")
class RetiredSkillTest(unittest.TestCase):
    """`codex-bridge` is no longer a skill: its programs stay in the release, its links go."""

    def setUp(self):
        raw = tempfile.TemporaryDirectory(); self.addCleanup(raw.cleanup)
        home = Path(raw.name) / "home"; self.paths = InstallPaths.for_home(home); self.release = home / "release"
        (self.release / "skills" / "workerbee").mkdir(parents=True)
        (self.release / "skills" / "codex-bridge" / "scripts").mkdir(parents=True)
        self.links = [d / "codex-bridge" for d in (self.paths.claude_skills, self.paths.codex_skills)]
        self.target = str(self.paths.current / "skills" / "codex-bridge")

    def old_receipt(self, target: str | None = "same", predecessor: str | None = None) -> InstallReceipt:
        """The receipt and links of a release that still installed codex-bridge as a skill."""
        owned = []
        for link in self.links:
            link.parent.mkdir(parents=True, exist_ok=True); link.symlink_to(self.target)
            owned.append(OwnedPath(link, "symlink", predecessor, self.target if target == "same" else target))
        return InstallReceipt("a" * 64, Path("/usr/bin/python3"), Path("/usr/bin/codex"), tuple(owned))

    def names(self, receipt): return {item.path.name for item in receipt.owned_paths}

    def test_owned_link_and_its_receipt_row_go(self):
        receipt = install_skill_links(self.paths, self.release, self.old_receipt())
        for link in self.links: self.assertFalse(os.path.lexists(link))
        self.assertEqual(self.names(receipt), {"workerbee"})

    def test_row_without_a_recorded_target_counts_as_ours(self):
        receipt = install_skill_links(self.paths, self.release, self.old_receipt(target=None))
        for link in self.links: self.assertFalse(os.path.lexists(link))
        self.assertEqual(self.names(receipt), {"workerbee"})

    def test_recorded_predecessor_comes_back(self):
        install_skill_links(self.paths, self.release, self.old_receipt(predecessor="/before"))
        for link in self.links: self.assertEqual(os.readlink(link), "/before")

    def test_changed_link_and_foreign_folder_stay(self):
        receipt = self.old_receipt()
        self.links[0].unlink(); self.links[0].symlink_to("/mine")
        self.links[1].unlink(); self.links[1].mkdir()
        receipt = install_skill_links(self.paths, self.release, receipt)
        self.assertEqual(os.readlink(self.links[0]), "/mine"); self.assertTrue(self.links[1].is_dir())
        self.assertEqual(self.names(receipt), {"workerbee"})  # no longer ours, so uninstall does not stop on them

    def test_unrecorded_folder_does_not_stop_the_install(self):
        self.links[0].mkdir(parents=True)
        receipt = install_skill_links(self.paths, self.release, InstallReceipt("a" * 64, Path("/usr/bin/python3"), None))
        self.assertTrue(self.links[0].is_dir()); self.assertEqual(self.names(receipt), {"workerbee"})

    def test_failure_right_after_the_removal_brings_the_link_back(self):
        receipt = self.old_receipt()
        journal = TransactionJournal(self.paths.journal).begin("install")
        with mock.patch.dict(os.environ, {"AGENTS_INC_FAIL_AFTER": "unlink"}), self.assertRaises(RuntimeError):
            install_skill_links(self.paths, self.release, receipt, journal=journal)
        self.assertFalse(os.path.lexists(self.links[0]))
        self.assertFalse(json.loads(self.paths.journal.read_text(encoding="utf-8"))["operations"][-1]["applied"])
        TransactionJournal.recover(self.paths.journal)
        for link in self.links: self.assertEqual(os.readlink(link), self.target)

    def test_relink_for_a_release_that_still_has_the_skill(self):
        self.assertEqual(relink_skills(self.paths, self.release), ())  # programs only: nothing to link
        (self.release / "skills/codex-bridge/SKILL.md").write_text("skill", encoding="utf-8")
        self.links[1].mkdir(parents=True)
        rows = relink_skills(self.paths, self.release)
        self.assertEqual([(r.path, r.target) for r in rows], [(self.links[0], self.target)])
        self.assertEqual(os.readlink(self.links[0]), self.target); self.assertFalse(self.links[1].is_symlink())


if __name__ == "__main__":
    unittest.main()
