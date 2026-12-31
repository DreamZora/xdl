"""Recheck the public inputs, every named configuration and the negative controls."""
import json
import unittest

from ..round2.widths.hardware import checksum, ram_vectors
from ..round3.scaling import oracle
from ..stage8b.storage.oracle import Case
from . import HERE, log, ram

TARGETS = {"sv", "v", "rtlil", "gates"}
CURRENT = json.loads((HERE / "stage12c.json").read_text())
PAST = json.loads((HERE.parent / "stage12c/results.json").read_text())
PROBES = json.loads((HERE / "results.json").read_text())


class DefinedRead(unittest.TestCase):
    def test_first_read_masked_write_retention_and_high_bit(self):
        case = Case("read_old", 9, 3)
        old = ram_vectors(case)
        self.assertEqual(old[1]["after"]["q"]["known"], 0)
        self.assertEqual(old[3]["after"]["q"]["known"], 0x155)
        for high in (128, 384):
            for primed in (False, True):
                previous = ram_vectors(case, high, primed)
                rows = list(ram.defined_rows(case, high, primed))
                self.assertEqual([r["inputs"] for r in rows], [r["inputs"] for r in previous])
                for row in rows:
                    for phase in ("before", "after"):
                        self.assertEqual(row[phase]["q"]["known"], 511)
                self.assertEqual(rows[0]["before"]["q"]["value"], 0)
                i = 3 if primed else 0
                seed = 127 if primed else 0
                self.assertEqual(rows[i + 1]["after"]["q"]["value"], seed)
                self.assertEqual(rows[i + 2]["after"]["q"]["value"], seed)
                merged = (seed & ~0x155) | (high & 0x155)
                self.assertEqual(rows[i + 3]["after"]["q"]["value"], merged)
                self.assertEqual(rows[i + 8]["after"]["q"]["value"], high)
                self.assertEqual(rows[i + 12]["before"]["q"]["value"], 127)
                self.assertEqual(rows[i + 12]["after"]["q"]["value"], 0)
                self.assertEqual(rows[i + 13]["after"]["q"]["value"], 127)

    def test_complete_replays_keep_negative_controls_separate(self):
        self.assertFalse(CURRENT["quick"])
        self.assertEqual(PROBES["compiler"], CURRENT["compilers"]["compiler"])
        self.assertEqual(CURRENT["channels"], PAST["channels"])
        for style in ("explicit", "typed"):
            old, new = PAST[style], CURRENT[style]
            for key in ("quant", "strip4", "strip5"):
                self.assertEqual(old[key], new[key])
                self.assertEqual(set(new[key]["hardware"]), TARGETS)
            self.assertEqual(set(new["ram"]), set(old["ram"]))
            for width, high, primed in [(8, 128, False), (9, 128, False), (9, 128, True), (9, 384, False)]:
                key = f"W{width}/{high}/primed={primed}"
                item = new["ram"][key]
                self.assertEqual(item["samples"], old["ram"][key]["samples"])
                self.assertEqual(item["source"], checksum(ram.source(style == "typed", high, primed)))
                self.assertEqual(item["trace"], CURRENT["explicit"]["ram"][key]["trace"])
                self.assertEqual(set(item["hardware"]), TARGETS)
                for t, cost in item["hardware"].items():
                    was = old["ram"][key]["hardware"][t]
                    self.assertNotIn("unwritten_differences", cost)
                    self.assertEqual(cost["mapped"]["flops"], was["mapped"]["flops"] + 1)
                    if key == "W9/128/primed=False":
                        self.assertEqual(len(was["unwritten_differences"]), 4)
            self.assertEqual(new["log"]["samples"], 2807)
            self.assertEqual(new["log"]["sources"]["ScaleLog.xum"], checksum(log.source()))
            self.assertEqual(set(new["log"]["hardware"]), TARGETS)
            for item in new["log"]["hardware"].values():
                self.assertEqual(item["mapped"]["flops"], 158)

    def test_first_difference_is_still_the_lost_write(self):
        expected, faulty = list(log.rows()), list(log.rows(lost=True))
        self.assertEqual(len(expected), 2807)
        self.assertEqual([r["inputs"] for r in faulty], [r["inputs"] for r in oracle.logged(False)])
        self.assertEqual(expected[:3], faulty[:3])
        self.assertEqual(expected[3]["before"], faulty[3]["before"])
        self.assertEqual(expected[3]["after"]["history"], {"known": 255, "value": 15})
        self.assertEqual(faulty[3]["after"]["history"], {"known": 255, "value": 7})
        self.assertEqual(PROBES["lost"]["first"], [4, "after", "history", "00001111", "00000111"])
        self.assertEqual(set(PROBES["lost"]["hardware"]), TARGETS)
        self.assertEqual(set(PROBES["widths"]), {"W9/D1", "W17/D5", "W65/D3"})
        for shape in PROBES["widths"].values():
            self.assertEqual(set(shape["hardware"]), TARGETS)

    def test_single_bit_and_first_edge_evidence(self):
        for name, expected in {"unwritten": ("xxxxx0", "000000"), "empty": ("000000", "000000"),
                               "variable": ("xxxxx0", "xxxxx0")}.items():
            item = PROBES["bit"][name]
            self.assertEqual((item["before"]["bits"], item["after"]["bits"]), expected)
            self.assertEqual(item["after"]["enabled_flops"], int(name == "variable"))
        self.assertEqual(set(PROBES["image_only"]), TARGETS)
        for result in PROBES["image_only"].values():
            self.assertEqual(result, dict(raw="xxxxxxxxx", mapped="0xxxxxxxx", remaining_matches=227))
