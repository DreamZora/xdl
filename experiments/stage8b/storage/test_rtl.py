import unittest

from .oracle import Case, word
from .rtl import bits, compare


class TraceTests(unittest.TestCase):
    def test_x_is_a_checked_value(self):
        case = Case("read_now", 8, 3)
        rows = case.rows()[:1]
        self.assertIsNone(compare(case, rows, "xxxxxxxx\nxxxxxxxx\n"))
        for value in ("00000000", "xxzxxxxx", "xxxxxxx1"):
            self.assertEqual(compare(case, rows, f"{value}\nxxxxxxxx\n"),
                             (1, "before", "q", "xxxxxxxx", value))
        self.assertEqual(bits(word(0x11, 0x55), 8), "x0x1x0x1")
        with self.assertRaisesRegex(ValueError, "invalid"):
            bits(word(1, 2), 8)

    def test_no_truncation_and_no_guess_before_reset(self):
        case = Case("read_old", 8, 3)
        rows = case.rows()[:1]
        self.assertIsNone(compare(case, rows, "xxxxxxxx\n00000000\n"))
        self.assertEqual(compare(case, rows, "xxxxxxxx\n000x0000\n"),
                         (1, "after", "q", "00000000", "000x0000"))
        for invalid in ("xxxxxxxx\n", "xxxxxxxx\n00000000\n00000000\n",
                        "xxxxxxxx\n00000000 11111111\n"):
            with self.assertRaises(ValueError):
                compare(case, rows, invalid)
