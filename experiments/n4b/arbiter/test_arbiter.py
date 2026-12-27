"""Small checks without CPU execution or synthesis tools."""
import unittest

from ...n4a import layout
from ...r6c.arbiter.bus import Bus
from ...r6c.arbiter.test_bus import collision
from ..control import BASE, SIZE
from . import compare
from .plan import compute, transfer

READY = dict(d_arready=1, d_rvalid=1, d_awready=1, d_wready=1, d_bvalid=1)


def schedule(job, retry=False):
    tx = transfer(job, first=True, retry=retry)
    row = next(tx)
    while True:
        yield row
        try:
            row = tx.send(READY)
        except StopIteration:
            return


class Arbiter(unittest.TestCase):
    def test_extended_window(self):
        # Repeat the original hand-scheduled collision on the final two words.
        bus = Bus(b"\xaa"*SIZE, True, size=SIZE)
        for n, (before, after) in enumerate(collision(), 1):
            before, after = before.copy(), after.copy()
            for frame in (before, after):
                for k in ("grant_addr", "d_awaddr", "c_araddr"):
                    if frame[k]:
                        frame[k] += SIZE-8
            bus.step(n, before, after)
        bus.drain(n)
        self.assertEqual(bus.memory[-8:].hex(), "7856341232aaaaaa")
        self.assertEqual(bus.memory[:-8], b"\xaa"*(SIZE-8))
        with self.assertRaisesRegex(ValueError, "1024"):
            Bus(bytes(SIZE), False)
        rows = collision()
        rows[0][0]["d_awaddr"] = BASE+SIZE-4
        with self.assertRaisesRegex(ValueError, "invalid 2 beats"):
            Bus(bytes(SIZE), False, size=SIZE).step(1, *rows[0])

    def test_completed_commands(self):
        for job, case in enumerate(layout.JOBS):
            rows = list(schedule(job))
            def valid(field):
                return [p for p in rows if p.get(field)]

            self.assertEqual(len(valid("d_arvalid")), 21)
            self.assertEqual(len(valid("d_rready")), 82)
            self.assertEqual(len(valid("d_awvalid")), 55)
            self.assertEqual(len(valid("d_bready")), 55)
            words = valid("d_wvalid")
            self.assertEqual(len(words), 219)
            self.assertEqual(sum(p["d_wlast"] for p in words), 55)
            self.assertEqual([p["d_wstrb"] for p in words], [15]*218+[7])
            final = bytes(v & 255 for v in case.quantized[-3:]) + b"\0"
            self.assertEqual(words[-1]["d_wdata"].to_bytes(4, "little"), final)
            stored = {p["store_index"]: p["store_sum"] for p in compute(job) if p["store"]}
            self.assertEqual(stored, {i: v & 0xffffffff for i, v in enumerate(case.sums)})

    def test_error_after_first_granted_burst(self):
        rows = list(schedule(0, retry=True))
        words = [p["d_wdata"] for p in rows if p.get("d_wvalid")]
        self.assertEqual(words, [v & 0xffffffff for v in layout.JOBS[0].sums[:4]])
        self.assertEqual(rows[-1], {"d_bready": 1})

    def test_independent_aw_w_stall(self):
        tx = transfer(0, True, False)
        row = next(tx)
        while not row.get("d_awvalid"):
            row = tx.send(READY)
        stalled = tx.send(dict(READY, d_wready=0))
        self.assertNotIn("d_awvalid", stalled)
        self.assertEqual(stalled["d_wdata"], row["d_wdata"])
        self.assertEqual(stalled, tx.send(dict(READY, d_wready=0)))
        self.assertEqual(tx.send(READY)["d_wdata"], layout.JOBS[0].sums[1] & 0xffffffff)

    def test_guard_is_checked(self):
        for offset in (0x5af, 0xdaf):
            image = bytearray(layout.expected())
            image[offset] ^= 1
            with self.assertRaisesRegex(ValueError, f"scan at {BASE+offset:#x}"):
                compare(image, "scan")
