"""The oracle and scripted faults use the frozen ROM without invoking Xumi."""
from struct import unpack_from
import unittest

from ...mcu.firmware import verify
from .. import layout
from . import DEVICE, EXIT, FINISH, RAM, STOP, TEXT, UART, image
from .audit import _Program, check, trace


class ExitProbe(_Program):
    """Leave EXIT observable even when the scripted operation stream is unfinished."""

    def _transfer(self, op, addr, mask=15, data=0):
        if op == "W" and addr == EXIT:
            return 0, 0
        return (yield from super()._transfer(op, addr, mask, data))

    def read_exit(self):
        for _ in range(40000):
            pins = self.outputs()
            if pins["retire"] and pins["pc"] == FINISH:
                return pins["mem_data"]
            self.step({"rst": 0})
        raise AssertionError("missing EXIT store")


class TestFirmware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.bus, cls.ram = trace((31, 42), (1, 0))

    def test_image_and_truncation(self):
        rom = image()
        self.assertEqual(len(rom), 1024)
        self.assertEqual(unpack_from("<I", rom, TEXT-4)[0], 0x6f)
        self.assertEqual(rom[TEXT:], bytes(1024-TEXT))
        with self.assertRaisesRegex(ValueError, "length"):
            verify(rom[:TEXT-4], rom[:TEXT])
        with self.assertRaisesRegex(ValueError, "0x80000280"):
            verify(rom[:TEXT-8] + bytes(4) + rom[TEXT-4:TEXT], rom[:TEXT])

    def test_two_jobs_and_completion(self):
        result = check(self.rows, self.bus, self.ram)
        self.assertEqual(result["busy"], [31, 42])
        self.assertEqual(result["uart_wait"], [1, 0])
        self.assertEqual(len(self.rows), 2235 + 5*74)
        self.assertEqual(len(self.bus), 3984 + 6*74)
        self.assertEqual(self.ram, layout.expected())
        self.assertEqual(self.rows[-1]["next_pc"], STOP)
        writes = [(addr, mask, data) for op, addr, mask, data, _ in self.bus if op == "W"]
        self.assertEqual([v for a, m, v in writes if a == DEVICE and m == 15], [1, 2, 1, 2])
        self.assertEqual([v for a, m, v in writes if a == UART and m == 1], [49, 50])
        self.assertEqual(writes[-1], (EXIT, 15, 1))
        self.assertEqual(check(*trace((0, 0)))["busy"], [0, 0])
        self.assertEqual(check(*trace((511, 511), (15, 15)))["exit"], 1)

    def test_tail_strobes_and_guards(self):
        writes = [(a, m, v) for op, a, m, v, _ in self.bus if op == "W"]
        for task, job in enumerate(layout.JOBS):
            self.assertIn((DEVICE+0x1bc, 1, job.pixels[-1] & 255), writes)
            tail = sum((x & 255) << (8*i) for i, x in enumerate(job.weights[-3:]))
            self.assertIn((DEVICE+0x284, 15, tail), writes)
            last = RAM + 2048*task + 0x5ac
            self.assertEqual([m for a, m, _ in writes if a == last], [1, 2, 4])
        for offset in (0xfd, 0x187, 0x5af, 0xdaf):
            corrupt = bytearray(self.ram)
            corrupt[offset] ^= 1
            with self.assertRaisesRegex(ValueError, f"RAM {RAM+offset:#x}"):
                check(self.rows, ram=corrupt)

    def test_reject_missing_extra_and_stale_accesses(self):
        wrong = self.rows.copy()
        n = next(i for i, row in enumerate(wrong) if row["mem_addr"] == DEVICE+16)
        wrong[n] = dict(wrong[n], rd_data=2)
        with self.assertRaisesRegex(ValueError, "job 1 .* PC .* rd_data"):
            check(wrong)
        for field in ("pc", "insn", "next_pc", "rd_we", "rd", "wmask", "mem_addr"):
            with self.subTest(field=field):
                bad = self.rows[:-1] + [dict(self.rows[-1], **{field: self.rows[-1][field] ^ 1})]
                with self.assertRaisesRegex(ValueError, field):
                    check(bad)
        with self.assertRaisesRegex(ValueError, "missing retirement"):
            check(self.rows[:-1])
        with self.assertRaisesRegex(ValueError, "unexpected AXI"):
            check(self.rows, self.bus + self.bus[-1:])
        n = next(i for i, x in enumerate(self.bus) if x[1] == DEVICE+0x400)
        with self.assertRaisesRegex(ValueError, "INT32.*y=0 x=0 channel=0"):
            check(self.rows, self.bus[:n] + self.bus[n+1:])
        stale = self.bus.copy()
        first, second = [i for i, x in enumerate(stale) if x[1] == DEVICE+0x800]
        stale[second] = stale[first]
        with self.assertRaisesRegex(ValueError, "job 2 .*INT8.*mb=0 nb=0"):
            check(self.rows, stale)

    def test_bounded_polls_report_firmware_failure(self):
        self.assertEqual(ExitProbe((512, 0), (0, 0)).read_exit(), 3)
        self.assertEqual(ExitProbe((0, 0), (16, 0)).read_exit(), 6)
