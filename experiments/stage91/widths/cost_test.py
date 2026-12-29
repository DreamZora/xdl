"""Offline checks for the stage 91 width and resource replay."""

from collections import Counter
from hashlib import sha256
import json
from unittest import TestCase

from . import cost


class CostTests(TestCase):
    def test_archive(self):
        archive = json.loads(cost.ARCHIVE.read_bytes())
        for key, digest in archive["files"].items():
            self.assertEqual(sha256(cost.source(*key.split("/"))).hexdigest(), digest)
        self.assertEqual(set(archive["formats"]), {"v", "sv", "rtlil", "gates"})
        records = archive["records"]
        self.assertEqual(len(records), 37)
        self.assertEqual(Counter(row["reference"] for row in records.values()),
                         {"std": 20, "trial": 10, None: 7})
        self.assertEqual(sum(row["levels"] for row in records.values()), 42506)
        for top, params, old in cost.specializations():
            key = top + "".join(f"_{k}{v}" for k, v in params.items())
            item = records[key]
            rows = cost.vectors(top, params)
            self.assertEqual((item["reference"], item["oracle"], item["levels"]),
                             (old, cost.fingerprint(rows), len(rows)))
            area = item["cost"]
            if top == "XStored":
                self.assertEqual(area, dict(flops=params["W"]+1, ready_depth=1,
                                            combinational=3, depth=3))
            elif top == "XExtend" or params["W"] == params["N"]:
                self.assertEqual(area, dict(flops=0, combinational=0, depth=0))
        for w, cells, depth in ((9, 10, 2), (13, 25, 6), (26, 64, 8), (27, 67, 8)):
            self.assertEqual(records[f"XNarrow_W{w}_N8"]["cost"],
                             dict(combinational=cells, depth=depth, flops=0))

    def test_unknowns(self):
        self.assertEqual(cost.narrow("0x10", 2), dict(low_bits="10", saturated="01", clipped="1"))
        self.assertEqual(cost.narrow("0x0000000", 8)["saturated"], "xxxxxxxx")
        self.assertEqual(cost.narrow("x01z", 4), dict(low_bits="x01z", saturated="x01z", clipped="0"))
        self.assertEqual(cost.narrow("0xxx", 1), dict(low_bits="x", saturated="0", clipped="x"))
        self.assertEqual(cost.narrow("1x00", 1), dict(low_bits="0", saturated="1", clipped="1"))
        rows = list(cost.stored(3))
        self.assertEqual([row[1]["data_out"] for row in rows[1::2]],
                         ["000", "x10", "x10", "01x", "01x", "xxx", "000"])
