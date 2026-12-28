"""An external budget is valid only for paths in the specified domain."""
from unittest import TestCase

from extensions.ice40.ram.timing import check_io


class Ports(TestCase):
    def setUp(self):
        self.budgets = {"a": dict(clock="c", direction="input"), "q": dict(clock="d", direction="output")}
        self.rows = [
            dict(input_port="a", capture="c", output_port=None, start="a", end="ff/D"),
            dict(input_port=None, launch="d", output_port="q", start="ff/Q", end="q"),
        ]

    def test_hidden_mixed_domain(self):
        check_io(self.rows, self.budgets)
        for wrong in (dict(self.rows[0], capture="d"), dict(self.rows[1], launch="c")):
            with self.assertRaisesRegex(ValueError, "unmodeled I/O clock path"):
                check_io(self.rows + [wrong], self.budgets)

    def test_bypass(self):
        with self.assertRaisesRegex(ValueError, "unmodeled I/O clock path"):
            check_io([dict(input_port="a", output_port="q", capture=None, launch=None,
                           start="a", end="q")], self.budgets)

    def test_unused_and_wrong_direction(self):
        with self.assertRaisesRegex(ValueError, "without physical path"):
            check_io(self.rows[:1], self.budgets)
        with self.assertRaisesRegex(ValueError, "unexpected I/O"):
            check_io([dict(self.rows[0], input_port="q")], self.budgets)
