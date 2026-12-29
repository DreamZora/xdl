"""Offline checks for the directed witnesses and archived hardware comparison."""
import json
from pathlib import Path
import unittest

from . import rle, uart


REPORT = json.loads(Path(__file__).with_name("results.json").read_bytes())


class Callers(unittest.TestCase):
    def test_delivery(self):
        for app, name in ((uart, "UartTx"), (rle, "BufferedRle")):
            self.assertEqual(set(REPORT[name]), set(app.DEPTH))
            for kind, item in REPORT[name].items():
                with self.subTest(name=name, kind=kind):
                    rows = app.vectors(kind)
                    self.assertEqual(len(rows), item["edges"])
                    observed = [dict(before=row.get("before"), after=row["expect"]) for row in rows]
                    self.assertEqual(app.check(kind, [row["inputs"] for row in rows], observed),
                                     item["transactions"])
                    self.assertEqual(set(item["hardware"]), {"sv", "v", "rtlil", "gates"})
                    self.assertEqual(item["orc"] == "ok", not item["source"]["array"])

    def test_first_frame_and_full_exchange(self):
        group = REPORT["UartTx"]
        self.assertEqual(group["registers"]["hardware"]["v"][:2], [112, 33])
        self.assertEqual(group["trial"]["hardware"]["v"][:2], [123, 36])
        self.assertEqual(group["fifo"]["hardware"], group["registers"]["hardware"])
        self.assertEqual(group["fifo"]["transactions"]["acceptance_edges"][:4], [2, 3, 4, 33])
        self.assertEqual(group["cut_ready"]["transactions"]["acceptance_edges"][:4], [2, 3, 4, 34])
        self.assertEqual(group["skid"]["transactions"]["first_delivery"], 32)
        for kind in ("native", "trial", "fifo", "sync_fifo"):
            self.assertEqual(uart.vectors(kind), uart.vectors("registers"))

    def test_rle_stall_and_valid_qualification(self):
        group = REPORT["BufferedRle"]
        self.assertEqual(group["fifo"]["hardware"], group["native"]["hardware"])
        self.assertEqual(group["stored"]["unguarded"], [5, "after", "data_out", 0, 128])
        for kind, item in group.items():
            expected = [22, "after", "last_out", 1, 0] if kind == "skid" else [2, "after", "last_out", 0, 1]
            self.assertEqual(item["fault"], expected)
            for fields in item["hardware"].values():
                self.assertEqual(fields[3], None if kind in ("skid", "cut_ready") else 3)
        for kind in ("fifo", "sync_fifo"):
            self.assertEqual(rle.vectors(kind), rle.vectors("native"))
