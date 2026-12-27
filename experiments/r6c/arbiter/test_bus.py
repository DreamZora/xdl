"""Hand-written collision: independent addresses, a stalled second W and late B."""
import unittest

from ..shared import BASE, INPUTS, OUTPUTS, SIZE
from .bus import Bus

IDLE = dict.fromkeys(INPUTS | OUTPUTS, 0)
for prefix in ("c_", "d_"):
    for ch in ("aw", "w", "ar"):
        IDLE[prefix+ch+"ready"] = 1


def collision():
    send = dict(IDLE, c_arvalid=1, c_araddr=BASE,
                d_awvalid=1, d_awaddr=BASE, d_awsize=2, d_awburst=1, d_awlen=1,
                d_wvalid=1, d_wdata=0x12345678, d_wstrb=15)
    second = dict(d_wvalid=1, d_wlast=1, d_wdata=0x98765432, d_wstrb=1)
    race = dict(IDLE, c_arready=0, d_awready=0, d_wready=0, c_req=1, d_req=1, grant=1,
                grant_addr=BASE, grant_last=1, rd_fire=1, rd_data=0xaaaaaaaa, **second)
    read = dict(IDLE, c_arready=0, c_rvalid=1, c_rdata=0xaaaaaaaa, d_awready=0, **second)
    first = dict(read, d_wready=0, d_req=1, grant=1, grant_dma=1, grant_write=1,
                 grant_addr=BASE, wr_fire=1, wr_data=0x12345678, wr_strb=15)
    last = dict(IDLE, d_awready=0, d_wready=0, d_req=1, grant=1, grant_dma=1,
                grant_write=1, grant_addr=BASE+4, grant_last=1, wr_fire=1, wr_data=0x98765432, wr_strb=1)
    error = dict(IDLE, d_awready=0, d_wready=0, d_bvalid=1, d_bresp=2)
    return [(send, race), (race, first), (first, read), (dict(read, c_rready=1), last),
            (last, error), (error, error), (dict(error, d_bready=1), IDLE)]


def run(rows):
    bus = Bus(b"\xaa"*SIZE, True)
    for n, (pre, post) in enumerate(rows, 1):
        bus.step(n, pre, post)
    bus.drain(n)
    return bus


class Collision(unittest.TestCase):
    def test_waits_and_old_read_snapshot(self):
        bus = run(collision())
        self.assertEqual(bus.memory[:8].hex(), "7856341232aaaaaa")
        self.assertEqual(bus.collisions, 1)
        cpu, dma = (p.summary() for p in bus.ports)
        self.assertEqual(cpu["wins"], 1)
        self.assertEqual(cpu["channels"]["r"], {"1": 1})
        self.assertEqual(dma["eligible_wait"], {"0": 1, "1": 1})
        self.assertEqual(dma["channels"]["w"], {"0": 1, "2": 1})
        self.assertEqual(dma["channels"]["b"], {"1": 1})
        self.assertEqual(dma["request_to_reply"]["write"], {"6": 1})

    def test_first_w_offer_starts_the_entire_burst(self):
        rows = collision()
        enter, pending = rows[0]
        data = {k: v for k, v in enter.items() if k.startswith("d_w")}
        rows[0] = enter | {k: pending[k] for k in data}, pending
        rows[0][0]["d_wready"] = 0
        rows.insert(0, (IDLE | data, dict(IDLE, d_wready=0)))
        dma = run(rows).ports[1].summary()
        self.assertEqual(dma["request_to_reply"]["write"], {"7": 1})

    def test_first_violation(self):
        for sample, name, value in (
            (1, "grant_dma", 1), (1, "rd_data", 0x12345678), (2, "d_wdata", 0),
            (2, "d_bvalid", 1), (3, "c_rdata", 0x12345678), (4, "wr_strb", 15),
            (4, "grant_last", 0), (5, "d_bresp", 0), (6, "d_bvalid", 0),
        ):
            with self.subTest(sample=sample, pin=name):
                rows = collision()
                pre, post = rows[sample-1]
                rows[sample-1] = pre, post | {name: value}
                with self.assertRaisesRegex(ValueError, f"sample {sample} after.{name}"):
                    run(rows)

    def test_lost_reply_and_illegal_burst(self):
        with self.assertRaisesRegex(ValueError, "unfinished dma"):
            run(collision()[:-1])
        rows = collision()
        rows[0][0]["d_awaddr"] = BASE + SIZE - 4
        with self.assertRaisesRegex(ValueError, "sample 1 d_awaddr"):
            run(rows)
