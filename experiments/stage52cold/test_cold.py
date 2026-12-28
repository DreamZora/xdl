"""Pin-probe identity, cold observation windows and wrong-write controls."""
import json
import unittest

from . import CONTROL, HERE, ORIGINAL, TAIL, TRACES, change
from .__main__ import CASES, base, difference, digest, hash_text, initial_window, references, vectors


class Cold(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())
        _, cls.prior, cls.sources = references()
        path = HERE.parent/"stage52ram"/"results.json"
        cls.long = json.loads(path.read_bytes())
        cls.digest = digest(path)

    def test_pin(self):
        pin = self.data["pin"]
        self.assertEqual(pin["bench"], digest(HERE/"Pin.sv"))
        self.assertEqual(pin["source"], self.long["tools"]["sha256"]["cells_sim"])
        self.assertEqual((pin["source"], pin["control"]), (ORIGINAL, CONTROL))
        self.assertEqual(pin["diff"].splitlines(), [
            "--- original.v", "+++ control.v", "@@ -75 +75 @@", "-\talways @* begin",
            "+\talways_comb begin"])
        self.assertEqual(pin["traces"], {k: v+TAIL for k,v in TRACES.items()})
        with self.assertRaisesRegex(ValueError, "unexpected model"):
            change(b"module SB_IO (\n\talways @* begin\n\t\tif (PIN_TYPE[3])\nendmodule\n")

    def test_six_routed_pairs(self):
        self.assertEqual(self.digest, self.data["stage52ram"])
        self.assertEqual(self.long["sources"], self.sources)
        self.assertEqual(self.long["tools"]["versions"], self.data["tools"])
        cases = self.data["cases"]
        self.assertEqual(set(cases), {k for _, _, k in CASES})
        self.assertEqual(len({r["routed"] for r in cases.values()}), 6)
        for d, _, k in CASES:
            row, origin, extended = cases[k], self.prior["cases"][k], self.long["cases"][k]["extra"]
            self.assertEqual(row["active"], dict(origin["physical"], SB_RAM40_4K=d//256))
            self.assertEqual(row["bench"], origin["sha256"]["bench.sv"])
            for name, prior, controls in (("base", origin, origin["trace"]["sha256"]),
                                          ("extra", extended, extended["expected"])):
                path = row[name]
                self.assertEqual(path["expected"], controls)
                self.assertEqual(path["control"], dict(sha256=controls, first=None, last=None, changed=0))
                self.assertEqual(path["original"]["first"]["actual"], prior["raw_io"]["first"])
                self.assertEqual(path["original"]["sha256"], prior["raw_io"]["sha256"])
                self.assertEqual(path["original"]["changed"], prior["raw_io"]["initial_unknown_bits"])

    def test_per_bit_cold_window(self):
        # Recalculate unknown-window lengths from the logical model alone.
        for depth in (256, 512):
            for name, (inputs, expected) in (("base", base(depth)), ("extra", vectors(depth)[:2])):
                records = expected.splitlines()[:-1]
                starts = [next(i for i,r in enumerate(records) if r[-1-bit] == "1") for bit in range(16)]
                for d, _, key in CASES:
                    if depth != d:
                        continue
                    report = self.data["cases"][key][name]
                    self.assertEqual(report["inputs"], hash_text(inputs))
                    self.assertEqual(report["expected"], hash_text(expected))
                    self.assertEqual(report["cycles"]*2-1, len(records))
                    result = report["original"]
                    self.assertEqual(sum(starts), result["changed"])
                    self.assertEqual(result["first"]["expected"], records[0])
                    self.assertEqual(result["last"]["expected"], records[max(starts)-1])
                self.assertEqual(sum(starts), 94 if name == "base" else 822)

    def test_wrong_data_and_late_x(self):
        for row in self.data["cases"].values():
            fault = row["fault"]
            self.assertEqual(fault["changed"], 4)
            self.assertEqual(fault["first"], dict(actual="5 S 0001001000110000 0110001101011100",
                                                  expected="5 S 0001001000110001 0110001101011100"))
            self.assertEqual(fault["last"], dict(actual="6 S 0001001000110000 0001001000110000",
                                                 expected="6 S 0001001000110001 0001001000110001"))
        with self.assertRaisesRegex(ValueError, "after first transition"):
            initial_window("1 S 0 xxxxxxxxxxxxxxx1\n2 P 0 xxxxxxxxxxxxxxxx\n",
                           "1 S 0 0000000000000001\n2 P 0 0000000000000001\n")
        with self.assertRaisesRegex(ValueError, "truncated"):
            difference("END 1\n", "1 S 0 0\nEND 1\n")
