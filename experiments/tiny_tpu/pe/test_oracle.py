"""Known answers at selected edges, independent of the vector generator."""
import json
from pathlib import Path
import unittest

from .oracle import INPUTS, OUTPUTS, vectors


def at(top, event):
    return list(vectors(top, quick=True))[event - 1]["expect"]


class Arithmetic(unittest.TestCase):
    def test_load_hold_reload_and_two_wrap_directions(self):
        self.assertEqual(at("Pe", 4), dict(act_out=3, psum_out=11, dbg_weight=254))
        self.assertEqual(at("Pe", 6), dict(act_out=4, psum_out=0xffffffff, dbg_weight=254))
        self.assertEqual(at("Pe", 8), dict(act_out=128, psum_out=249, dbg_weight=128))
        self.assertEqual(at("Pe", 10)["psum_out"], 0x80003fff)
        self.assertEqual(at("Pe", 12)["psum_out"], 0x7fffc080)

    def test_distinct_directions(self):
        # Right consumes the previous activation, its own incoming sum and weight.
        self.assertEqual(at("PeRow", 6)["act_out1"], 3)
        self.assertEqual(at("PeRow", 8)["psum_out1"], 25)  # 5 + 4*5
        # Lower consumes the previous sum, its own incoming activation and weight.
        self.assertEqual(at("PeColumn", 6)["psum_out1"], 0xffffffe8)  # 11 - 5*7
        self.assertEqual(at("PeColumn", 8)["psum_out1"], 27)  # -1 + 4*7
        self.assertEqual(at("PeColumn", 8)["act_out1"], 4)

    def test_in_flight_reset_has_no_residue(self):
        for top, outputs in OUTPUTS.items():
            for event in (1, 2, 15, 16, 17, 22, 23):
                self.assertEqual(at(top, event), dict.fromkeys(outputs, 0))
            self.assertEqual(at(top, 24), at(top, 4))
        self.assertEqual(at("PeRow", 18)["act_out1"], 0)
        self.assertEqual(at("PeColumn", 18)["psum_out1"], 0)

    def test_short_replay_is_the_single_pe_prefix(self):
        short = Path(__file__).resolve().parents[3] / "examples/tiny_tpu/short.jsonl"
        self.assertEqual(list(map(json.loads, short.read_text().splitlines())),
                         list(vectors("Pe", quick=True)))

    def test_full_schedule_and_ports(self):
        for top, inputs in INPUTS.items():
            rows = list(vectors(top))
            self.assertEqual(len(rows), 1052)
            self.assertEqual(rows[:24], list(vectors(top, quick=True)))
            self.assertEqual(sum(r["inputs"]["clk"] > l["inputs"]["clk"]
                                 for l, r in zip(rows, rows[1:])), 523)
            for row in rows:
                for values, schema in [(row["inputs"], inputs), (row["expect"], OUTPUTS[top])]:
                    self.assertEqual(list(values), list(schema))
                    for key, width in schema.items():
                        self.assertTrue(0 <= values[key] < 1 << width)
                if top == "PeRow":
                    self.assertLessEqual(row["inputs"]["load0"] + row["inputs"]["load1"], 1)
