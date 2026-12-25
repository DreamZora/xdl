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
