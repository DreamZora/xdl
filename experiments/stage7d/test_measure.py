import unittest

from .measure import compare, two, verify


class Verification(unittest.TestCase):
    bits = b"0000\n0111\n1000\n"
    times = b"segments 11 22 33\n"

    def test_complete_trace(self):
        for engine, trailer in (("icarus", b"tb.sv:35: $finish called at 6 (1s)\n"),
                                ("verilator", b"- tb.sv:35: Verilog $finish\n")):
            result = verify(engine, self.bits + b"end 3\n" + trailer, self.times, self.bits, 3)
            self.assertEqual(result, dict(read_ns=11, kernel_ns=22, write_ns=33))
        self.assertEqual(two(self.bits), b"0000\n0111\n")

    def test_corrupt_and_incomplete(self):
        for output in (self.bits[:-1], self.bits + b"0000\n", self.bits.replace(b"0111", b"0x11"),
                       self.bits.replace(b"0111", b"1111"), b"0111\n0000\n1000\n"):
            with self.assertRaisesRegex(ValueError, "record"):
                verify("icarus", output + b"end 3\n", self.times, self.bits, 3)
        for suffix in (b"", b"end 2\n", b"end 3\nend 3\n", b"end 3\n1111\n"):
            with self.assertRaises(ValueError):
                verify("verilator", self.bits + suffix, self.times, self.bits, 3)
        with self.assertRaises(ValueError):
            verify("icarus", self.bits + b"end 3\n", b"", self.bits, 3)

    def test_raw_cli_and_first_difference(self):
        with self.assertRaisesRegex(ValueError, "record 2"):
            compare(b"ok\nwrong\n", b"ok\nexpected\n")
        with self.assertRaises(ValueError):
            verify("rust", self.bits, b"unexpected", self.bits, 3)


class CompleteFeedback(unittest.TestCase):
    def test_four_modes_balance_positions_and_neighbors(self):
        from collections import Counter
        from itertools import pairwise, permutations
        from .feedback import MODES, order
        for i in range(4):
            rows = [order(i, r) for r in range(4)]
            for position in zip(*rows):
                self.assertEqual(Counter(position), Counter(MODES))
            self.assertEqual(Counter(p for row in rows for p in pairwise(row)),
                             Counter(permutations(MODES, 2)))

    def test_accounting_excludes_short_run_and_keeps_rtl_build(self):
        from .feedback import validate_trial
        row = dict(export_ns=1, lint_ns=2, compile_ns=3, run_ns=100, verify_ns=4, total_ns=110,
                   build_kib=60, peak_kib=80, run_kib=50, trace_bytes=10, first_two_ns=30,
                   read_ns=9, kernel_ns=30, write_ns=5)
        validate_trial(row, True)
        for change in [dict(total_ns=104), dict(total_ns=140), dict(peak_kib=55),
                       dict(kernel_ns=0), dict(run_ns=-1), dict(verify_ns=0)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_trial(row | change, True)
        with self.assertRaises(ValueError):
            validate_trial(row, False)
        cli = row | dict(export_ns=0, lint_ns=0, compile_ns=0, total_ns=104, build_kib=0,
                         read_ns="", kernel_ns="", write_ns="")
        validate_trial(cli, False)
        with self.assertRaises(ValueError):
            validate_trial(cli | {"kernel_ns": 30}, False)
