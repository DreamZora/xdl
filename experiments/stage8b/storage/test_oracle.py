from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .oracle import Case, cases, export, fifo, ram, word


class StorageTests(unittest.TestCase):
    def test_inventory(self):
        digest = sha256()
        counts = dict(Ram=0, Fifo=0)
        samples = dict(Ram=0, Fifo=0)
        for case in cases():
            rows = case.rows()
            self.assertEqual(rows[0]["inputs"]["rst"], 1)
            self.assertEqual(rows[0]["before"] is None, case.mode != "read_now")
            self.assertTrue(all(row["before"] is not None for row in rows[1:]))
            if case.mode == "fifo":
                self.assertEqual(rows[-1]["after"]["used"]["value"], 0)
            counts[case.top] += 1
            samples[case.top] += len(rows)
            data = json.dumps([case.name, rows], sort_keys=True, separators=(",", ":"))
            digest.update(data.encode())
        self.assertEqual(counts, dict(Ram=45, Fifo=21))
        self.assertEqual(samples, dict(Ram=5391, Fifo=7230))
        self.assertEqual(digest.hexdigest(),
                         "a9ad44d293aa1565d42365d06c21b33f7d8be4d33a9f8cdb2d581bb2cce10d09")

    def test_fifo_delivery_coverage(self):
        # Count offers only at the accepting edge. A held valid signal does
        # not create another item. Reset discards the queue before handshakes.
        accepted = delivered = cancelled = exchanged = stalled = 0
        for case in cases():
            if case.mode != "fifo":
                continue
            pending = 0
            for row in case.rows():
                p, b = row["inputs"], row["before"]
                if p["rst"]:
                    cancelled += pending
                    pending = 0
                else:
                    put = p["valid_in"] and b["ready_in"]["value"]
                    take = p["ready_out"] and b["valid_out"]["value"]
                    accepted += put
                    delivered += take
                    exchanged += put and take and pending == case.depth
                    stalled += b["valid_out"]["value"] and not p["ready_out"]
                    pending += put - take
                self.assertEqual(row["after"]["used"]["value"], pending, case.name)
            self.assertEqual(pending, 0, case.name)
        self.assertEqual(accepted, delivered + cancelled)
        self.assertEqual((accepted, delivered, cancelled, exchanged, stalled),
                         (3066, 2901, 165, 876, 2955))

    def test_masked_collision_and_hold(self):
        pins = dict(rst=0, re=1, we=1, waddr=0, raddr=0, wdata=0xa5, mask=0xff)
        stimuli = [dict(pins, rst=1), pins, dict(pins, wdata=0x3c, mask=0x0f),
                   dict(pins, re=0), dict(pins, rst=1, wdata=0), dict(pins, we=0)]
        for mode, collided in (("read_old", 0xa5), ("read_new", 0xac), ("read_now", 0xac)):
            rows = list(ram(8, 1, mode, stimuli))
            self.assertEqual(rows[2]["after"]["q"], word(collided, 255))
            self.assertEqual(rows[3]["after"]["q"], word(0xa5 if mode == "read_now" else collided, 255))
            self.assertEqual(rows[4]["after"]["q"], word(0xa5 if mode == "read_now" else 0, 255))
            self.assertEqual(rows[5]["after"]["q"], word(0xa5, 255))

    def test_unknowns_and_bad_addresses(self):
        pins = dict(rst=0, re=1, we=1, waddr=0, raddr=0, wdata=0x01, mask=0x0f)
        stimuli = [dict(pins, rst=1), pins, dict(pins, waddr=1, raddr=1, mask=0xff),
                   dict(pins, wdata=0x80, mask=0xf0)]
        rows = list(ram(8, 1, "read_now", stimuli))
        self.assertEqual(rows[0]["before"]["q"], word(0, 0))
        self.assertEqual(rows[1]["after"]["q"], word(1, 15))
        self.assertEqual(rows[2]["after"]["q"], word(0, 255))
        self.assertEqual(rows[3]["before"]["q"], word(1, 15))
        self.assertEqual(rows[3]["after"]["q"], word(0x81, 255))

    def test_old_head_and_reset(self):
        send = dict(rst=0, valid_in=1, data_in=3, ready_out=1)
        stall = dict(send, data_in=4, ready_out=0)
        start = [dict(send, rst=1), send, stall]
        rows = list(fifo(8, 1, start + [dict(stall, ready_out=1), dict(send, rst=1)]))
        self.assertEqual(rows[1]["before"]["valid_out"], word(0, 1))
        self.assertEqual(rows[2]["before"]["ready_in"], word(0, 1))
        self.assertEqual(rows[3]["before"]["data_out"], word(3, 255))
        self.assertEqual(rows[3]["after"]["data_out"], word(4, 255))
        self.assertEqual(rows[4]["before"]["used"], word(1, 1))
        self.assertEqual(rows[4]["after"]["used"], word(0, 1))
        with self.assertRaisesRegex(ValueError, "changed a blocked offer"):
            list(fifo(8, 1, start + [send]))

    def test_export(self):
        with TemporaryDirectory() as tmp:
            for case in (Case("read_new", 8, 3), Case("fifo", 17, 16)):
                rows = case.rows()
                export(Path(tmp), case, rows)
                path = Path(tmp) / case.name
                self.assertEqual((path / f"{case.top}.xdl").read_text(), case.source())
                meta = json.loads((path / "case.json").read_text())
                self.assertEqual(meta["params"], case.params)
                self.assertEqual(meta["samples"], len(rows))
                inputs = (path / "inputs.jsonl").read_text().splitlines()
                traces = (path / "oracle.jsonl").read_text().splitlines()
                for i, (pins, trace, row) in enumerate(zip(inputs, traces, rows, strict=True), 1):
                    self.assertEqual(json.loads(pins), dict(inputs=row["inputs"]))
                    self.assertEqual(json.loads(trace),
                                     dict(sample=i, before=row["before"], after=row["after"]))
