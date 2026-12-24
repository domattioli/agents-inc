"""#135: `pip show <name>` is a default Bash grant of a Claude delegate; options and other pip subcommands are not.

The harness reads the rules, not this file. The matcher below follows its documented wildcard rules: `*` is any text,
a single trailing " *" also matches the bare command, and a deny rule wins over an allow rule. Compound commands,
redirects and leading variable assignments are handled by the harness itself and are not modelled here."""
import re
import unittest
from unittest import mock

from agents_inc.install import dispatch

SPEC = {"snapshot": "snap", "gates": {"allow": False}}


def matches(rule: str, command: str) -> bool:
    if not rule.startswith("Bash("):
        return False
    body = rule[5:-1]
    if body.endswith(" *") and body.count("*") == 1 and command == body[:-2]:
        return True
    return re.fullmatch(".*".join(re.escape(part) for part in body.split("*")), command, re.DOTALL) is not None


def granted(command: str, bash_allow=()) -> bool:
    allowed, denied = dispatch.tool_grants(SPEC, None, list(bash_allow), "/run")
    return any(matches(r, command) for r in allowed) and not any(matches(r, command) for r in denied)


class PipShowTest(unittest.TestCase):
    def test_pip_show_with_package_names_is_granted(self):
        for command in ("pip show requests", "pip show scikit-learn", "pip show zope.interface numpy"):
            with self.subTest(command=command):
                self.assertTrue(granted(command), command)

    def test_options_and_other_commands_are_not_granted(self):
        for command in ("pip show --log out.txt requests", "pip show requests --log out.txt", "pip show -f requests",
                        'pip show "--log" out.txt requests', "pip show requests '-f'", "pip show \\-f requests",
                        "pip show $EXTRA", "pip show requests {--log,out.txt}", "pip show requests\t--log out.txt",
                        "pip --log out.txt show requests", "pip install requests", "pip uninstall requests",
                        "pip download requests", "pip list", "pip showx requests", "pip3 show requests",
                        "python3 -m pip show requests"):
            with self.subTest(command=command):
                self.assertFalse(granted(command), command)

    def test_a_brief_that_grants_pip_show_keeps_its_options(self):
        for prefix in ("pip show", "pip", "pip show -f"):
            with self.subTest(prefix=prefix):
                self.assertTrue(granted("pip show -f requests", [prefix]))

    def test_a_brief_that_grants_another_pip_command_does_not_open_pip_show_options(self):
        self.assertTrue(granted("pip list", ["pip list"]))
        self.assertFalse(granted("pip show --log out.txt requests", ["pip list"]))

    def test_a_worker_gets_pip_show_only_when_its_lead_holds_it(self):
        with mock.patch.object(dispatch, "_GRANT_CEILING", (["Read", "Glob", "Grep"], [])):
            allowed = dispatch.tool_grants(SPEC, None, [], "/run")[0]
        self.assertNotIn("Bash(pip show *)", allowed)

    def test_a_read_only_run_gets_no_shell_grant(self):
        allowed = dispatch.tool_grants(SPEC, None, [], "/run", read_only=True)[0]
        self.assertFalse([r for r in allowed if r.startswith("Bash(")])


if __name__ == "__main__":
    unittest.main()
