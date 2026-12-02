import unittest
from agents_inc.install.dispatch import denied_bash_commands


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
