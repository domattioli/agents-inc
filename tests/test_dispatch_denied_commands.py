import contextlib
import io
import unittest
from agents_inc.install.dispatch import denied_bash_commands, record_denied_commands


class DeniedCommandsTest(unittest.TestCase):
    def test_prefixes_and_redirect(self):
        commands = ["echo hi > output", "/usr/bin/time python3 script.py", "sysctl kern.osrelease", "pip show example"]
        payload = {"permission_denials": [{"tool_name": "Bash", "tool_use_id": str(i), "tool_input": {"command": c}} for i, c in enumerate(commands)]}
        self.assertEqual(denied_bash_commands(payload), [
            {"command": commands[0], "prefix": "echo"},
            {"command": commands[1], "prefix": "/usr/bin/time python3"},
            {"command": commands[2], "prefix": "sysctl"},
            {"command": commands[3], "prefix": "pip show"},
        ])

    def test_empty(self):
        self.assertEqual(denied_bash_commands({"permission_denials": []}), [])


class DeniedHintTest(unittest.TestCase):
    """#135 item 5: the hint must be a change that can allow the call. dispatch refuses some prefixes before launch, and
    Claude Code checks each part of a compound command and each output redirect by itself."""

    def hint(self, command):
        payload = {"permission_denials": [{"tool_name": "Bash", "tool_input": {"command": command}}]}
        spec, err = {}, io.StringIO()
        with contextlib.redirect_stderr(err):
            record_denied_commands(spec, {"denied_commands": denied_bash_commands(payload)})
        self.assertEqual(len(spec["denied_commands"]), 1)
        self.assertEqual(len(err.getvalue().splitlines()), 1)
        self.assertIn(f"denied: Bash `{command}`", err.getvalue())
        return err.getvalue()

    def test_a_plain_command_keeps_the_short_hint(self):
        self.assertEqual(self.hint("pip show example"),
                         'denied: Bash `pip show example`; to allow it add BASH_ALLOW ["pip show"] to the slots '
                         '(the default allowlist does not change)\n')
        self.assertNotIn("redirect", self.hint("sysctl kern.osrelease"))

    def test_an_output_redirect_names_its_target(self):
        for command, target in (("echo hi > output", "output"), ("echo hi >>'/tmp/my log'", "/tmp/my log"),
                                ("pytest -q 2>err.txt", "err.txt"), ("pytest -q &> all.txt", "all.txt")):
            with self.subTest(command=command):
                self.assertIn(f"BASH_ALLOW does not cover the redirect to `{target}`", self.hint(command))

    def test_a_redirect_that_writes_no_file_is_not_named(self):
        for command in ("pytest -q 2>&1", "pytest -q >/dev/null", "grep '>' a.txt", "sort < in.txt"):
            with self.subTest(command=command):
                self.assertNotIn("redirect", self.hint(command))

    def test_wrapper_and_assignment_are_not_the_prefix(self):
        self.assertIn('BASH_ALLOW ["pytest"]', self.hint("timeout 60 pytest -q"))
        text = self.hint("FOO=1 python3 tool.py")
        self.assertIn('BASH_ALLOW ["python3 tool.py"]', text)
        self.assertIn("without `FOO=1`", text)

    def test_a_compound_command_names_every_part(self):
        text = self.hint("cd sub && npm test | tee out.log; npm test")
        self.assertIn('BASH_ALLOW ["npm test", "tee"]', text)
        self.assertIn("one plain command per Bash call", text)

    def test_a_prefix_that_dispatch_refuses_is_never_suggested(self):
        for command in ("curl https://example.com", "git push origin main", "sudo ls", "rm -rf build", "cd /elsewhere"):
            with self.subTest(command=command):
                text = self.hint(command)
                self.assertNotIn("to allow it add", text)
                self.assertIn("no BASH_ALLOW entry can allow it", text)
        text = self.hint("npm test; rm -rf build")  # one part can be granted, the other is named as refused
        self.assertIn('BASH_ALLOW ["npm test"]', text)
        self.assertIn("dispatch never grants `rm`", text)

    def test_a_git_option_is_never_a_prefix(self):
        """`git -C` as a grant would allow `git -C x push` too."""
        for command in ("git -C sub status", "/usr/bin/time git -C sub status"):
            with self.subTest(command=command):
                self.assertNotIn("BASH_ALLOW [", self.hint(command))

    def test_a_redirect_next_to_a_substitution_names_the_outer_target(self):
        for command in ("cat > /etc/hosts $(echo > /dev/null)", "cat <(ls) > /etc/hosts", "cat < in 2>&1 > /etc/hosts"):
            with self.subTest(command=command):
                self.assertIn("`/etc/hosts`", self.hint(command))

    def test_a_substitution_is_named(self):
        self.assertIn("$( )", self.hint("echo $(curl -s https://x.example/)"))
        self.assertNotIn("$( )", self.hint("echo hi"))
        self.assertNotIn("$( )", self.hint("echo $((1 + 2))"))

    def test_an_unterminated_quote_still_reports(self):
        self.assertIn('BASH_ALLOW ["echo"]', self.hint("echo 'oops"))
