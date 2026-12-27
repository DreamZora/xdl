"""Offline counterexamples. A local one-cycle memory bypasses Lite and arbitration."""
from struct import pack_into, unpack_from
import unittest

from ...interrupts.local import INPUTS, MRET
from ...r6b.model import Core
from .. import firmware as fw
from . import _retired, workload


def _trace(profile):
    rom, ram = fw.image(profile), bytearray(fw.data())
    core = Core()
    status = deadline = 0
    retry = profile == "retry"
    rows, useful = [], {}
    reply = None
    discard = False

    def lines():
        return dict(busy=int(status == 1), done=int(status == 2),
                    error=int(status == 4), irq=int(status >= 2), meip=int(status >= 2))

    for n in range(1, 5000):
        pins = dict.fromkeys(INPUTS, 0) | dict(
            rst=int(n == 1), req_ready=int(reply is None), meip=lines()["irq"],
            rsp_valid=int(reply is not None), rdata=reply[3] if reply else 0)
        _, _, before = core.step(pins)
        pre = before | lines() | dict(start=0, ack=0)
        if reply and not (discard or pre["interrupt"]):
            useful[n] = reply
        reply = None
        if n == deadline:
            status = 4 if retry else 2
            retry = False
            if status == 2:
                ram[0x200:0x200+253] = ram[0x40:0x40+253]
        if n > 1 and pre["req_valid"]:
            addr, data = pre["addr"], pre["wdata"]
            discard = pre["retire"] and addr != pre["next_pc"]
            if pre["fetch"]:
                reply = ("F", addr, 0, unpack_from("<I", rom, addr-fw.BASE)[0], 0)
            elif pre["write_en"]:
                reply = ("W", addr, 15, data, 0)
                if addr == 0x200c:
                    pre["start"], pre["ack"] = int(data == 1), int(data == 2)
                    status = pre["start"]
                    if status:
                        deadline = n+25
                elif addr >= fw.DATA:
                    pack_into("<I", ram, addr-fw.DATA, data)
            else:
                read = status if addr == 0x200c else unpack_from("<I", ram, addr-fw.DATA)[0]
                reply = ("R", addr, 0, read, 0)
        post = core.outputs(pins | dict(meip=lines()["irq"])) | lines()
        rows.append((pins, post, pre if n > 1 else None))
        if pre["retire"] and pre["mem_addr"] == fw.EXIT:
            return rows, useful, rom
    raise AssertionError("offline firmware timeout")


class RetirementTest(unittest.TestCase):
    def test_programs(self):
        for profile in fw.PROFILES:
            events, report = _retired(*_trace(profile))
            self.assertEqual(report["irq_count"], 1 + int(profile == "retry"))
            self.assertEqual(workload.check(events, profile)["exit"], 1)

    def test_ram_probe_cannot_shadow_writeback(self):
        # The first LUI writes x8 while the shared read-data probe is idle.
        rows, useful, rom = _trace("quiet")
        first = next(pre for _, _, pre in rows[1:] if pre["retire"])
        self.assertEqual((first["pc"], first["rd"], first["rd_data"]), (fw.BASE, 8, 0x2000))
        first["mem_rd_data"] = 0
        _retired(rows, useful, rom)
        first["rd_data"] = first["mem_rd_data"]
        with self.assertRaisesRegex(ValueError, "writeback"):
            _retired(rows, useful, rom)

    def test_corrupted_retirements(self):
        rows, useful, rom = _trace("retry")
        for pick, port, key in (
            (lambda p: p["interrupt"], 2, "meip"),
            (lambda p: p["interrupt"], 2, "interrupt"),
            (lambda p: p["interrupt"], 1, "mepc"),
            (lambda p: p["interrupt"], 1, "mcause"),
            (lambda p: p["insn"] == MRET, 2, "next_pc"),
            (lambda p: p["insn"] == MRET, 1, "mstatus"),
            (lambda p: p["insn"] & 127 == 0x33, 2, "rd_data"),
            (lambda p: p["insn"] & 127 == 0x63, 2, "next_pc"),
            (lambda p: p["rmask"], 2, "mem_addr"),
            (lambda p: p["wmask"], 2, "wmask"),
            (lambda p: p["mem_addr"] == fw.EXIT, 2, "mem_data"),
        ):
            view = next(row[port] for row in rows[1:] if pick(row[2]))
            view[key] ^= 1
            with self.subTest(pin=key), self.assertRaises(ValueError):
                _retired(rows, useful, rom)
            view[key] ^= 1
