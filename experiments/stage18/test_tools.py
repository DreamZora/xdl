import subprocess
import sys
import unittest

from xumi_tools.__main__ import COMMANDS


class Dispatcher(unittest.TestCase):
    def run_tool(self, *args):
        return subprocess.run([sys.executable, "-m", "xdl_tools", *args],
                              capture_output=True, timeout=15)

    def test_help(self):
        overview = self.run_tool("--help")
        self.assertEqual(overview.returncode, 0)
        for command in COMMANDS:
            with self.subTest(tool=command):
                self.assertIn(command.encode(), overview.stdout)
                result = self.run_tool(command, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(b"usage:", result.stdout.lower())

    def test_unknown_command_and_inner_error(self):
        for args in (("unknown",), ("project", "--unknown")):
            result = self.run_tool(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b'Traceback', result.stderr)

    def test_format(self):
        args = ("editor", "fmt", "examples/blink/next.xdl")
        actual = self.run_tool(*args)
        self.assertEqual(actual.returncode, 0, actual.stderr)
        self.assertEqual(actual.stdout, subprocess.check_output(
            [sys.executable, "-m", "xdl_tools.editor", *args[1:]]))
