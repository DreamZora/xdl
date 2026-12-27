"""Small synthetic drivers, using the standalone RAM model only to supply pins."""
from copy import deepcopy
import unittest

from .. import firmware as fw
from ..shared import BASE, INPUTS
from ..shared.oracle import Scoreboard, address, payload
from . import audit


def fixture(profile, tail=1):
    board = Scoreboard()
    board.memory[:] = fw.data()
    rows = []
    retry = int(profile == "retry")
    idle = dict(busy=0, done=0, error=0, irq=0)
    state = idle

    def tick(*offers, status=None, **args):
        nonlocal state
        pins = dict.fromkeys(INPUTS, 0)
        pins.update(inject=retry, start=0, ack=0, c_bready=1, c_rready=1, d_bready=1, d_rready=1)
        for p in offers:
            pins.update(p)
        pins.update(args)
        _, after, before = board.step(pins)
        for view in (before, after):
            view["mem_rd_data"] = view.pop("rd_data")
            view["rd_data"] = 123  # unrelated CPU register writeback
        pre = pins | before | state if rows else None
        state = status or state
        rows.append((pins, pins | after | state, pre))
        return before

    def wait(key, *offer):
        for _ in range(10):
            pre = tick(*offer)
            if pre[key]:
                return pre
        raise ValueError(f"fixture timed out at {key}")

    tick(rst=1)
    for fail in range(retry, -1, -1):
        tick(start=1, src=fw.SRC, dst=fw.DST, length=fw.LENGTH, status=dict(idle, busy=1))
        for i in range(1 if fail else 16):
            race = profile == "race" and i == 0
            read = address("d_ar", fw.SRC-BASE+16*i, 4)
            tick(read, address("c_ar", fw.SCRATCH-BASE) if race else {})
            words = [wait("d_rvalid")["d_rdata"] for _ in range(4)]
            write = address("d_aw", fw.DST-BASE+16*i, 4)
            scratch = address("c_aw", fw.SCRATCH-BASE) | payload("c", 1)
            tick(write, payload("d", words[0], last=0), scratch if race else {})
            for j in (1, 2, 3):
                mask = tail if (i, j) == (15, 3) else 15
                wait("d_wready", payload("d", words[j], mask, int(j == 3)))
            tick()
            terminal = dict(idle, done=1-fail, error=fail, irq=1)
            tick(status=terminal if fail or i == 15 else None)
        tick(ack=1, status=idle)
    for offset in [i+j for i in range(0, 256, 4) for j in (0x40, 0x200)] + [0x3c, 0x140, 0x1fc, 0x300]:
        tick(address("c_ar", offset))
        wait("c_rvalid")
    for offset, value in ((0x3f0, 1+retry), (0x3f4, retry), (0x3fc, 1)):
        tick(address("c_aw", offset), payload("c", value))
        wait("c_bvalid")
    return rows, bytes(board.memory)


class FirmwareEffects(unittest.TestCase):
    def test_profiles(self):
        for profile in fw.PROFILES:
            with self.subTest(profile=profile):
                rows, final = fixture(profile)
                report = audit(rows, profile, final)
                self.assertEqual(len(report["writes"]), {"race": 68, "retry": 71, "quiet": 67}[profile])
                self.assertEqual(report["collisions"], 2 if profile == "race" else 0)
                self.assertEqual(report["guards"], 755 if profile == "race" else 759)
                self.assertEqual([c["error"] for c in report["commands"]], [1, 0] if profile == "retry" else [0])

    def test_cpu_writeback_cannot_hide_a_bad_ram_read(self):
        rows, final = fixture("quiet")
        view = next(r[2] for r in rows if r[2] and r[2]["rd_fire"])
        view["rd_data"] = view["mem_rd_data"]
        view["mem_rd_data"] ^= 1
        with self.assertRaisesRegex(ValueError, "before.rd_data"):
            audit(rows, "quiet", final)
        self.assertNotEqual(view["rd_data"], view["mem_rd_data"])

    def test_invalid_tail_even_when_consistent_with_ram(self):
        rows, final = fixture("quiet", tail=15)
        with self.assertRaisesRegex(ValueError, "dma physical"):
            audit(rows, "quiet", final)

    def test_full_scan(self):
        rows, final = fixture("quiet")
        for index in (0, 64, 512, 765, 1016, 1023):
            with self.subTest(index=index):
                bad = bytearray(final)
                bad[index] ^= 1
                with self.assertRaisesRegex(ValueError, f"scan at {BASE+index:#x}"):
                    audit(rows, "quiet", bytes(bad))

    def test_injection_without_ack_or_before_landing(self):
        rows, final = fixture("retry")
        for pin, value, key in (("ack", 0, "ack"), ("irq", 1, "wr_fire")):
            bad = deepcopy(rows)
            row = next(r for r in bad if r[2] and r[2][key])
            row[2 if pin == "ack" else 1][pin] = value
            with self.assertRaisesRegex(ValueError, "after.(error|irq)"):
                audit(bad, "retry", final)
