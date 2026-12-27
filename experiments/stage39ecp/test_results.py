"""Offline checks for complete digital traces and separated EBR timing evidence."""
import json
from unittest import TestCase

from ..stage39b.shared import DEPTHS, VARIANTS, check, samples
from . import CASES, HERE


def expected(depth):
    lines = []
    for step, (_, _, before, after) in enumerate(samples(depth), 1):
        for phase, values in (("P", before), ("S", after)):
            if values is not None:
                lines.append(f"{step} {phase} {values['q']:016b} {values['delayed']:016b}")
    lines.append(f"END {step}")
    return check("\n".join(lines)+"\n", depth)


class EcpCosts(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.saved = json.loads((HERE/"result.json").read_bytes())
        cls.rows = {(r["depth"], r["variant"]): r for r in cls.saved["cases"]}

    def test_inputs_and_fault(self):
        self.assertEqual(len(self.saved["cases"]), len(CASES))
        self.assertEqual(set(self.rows), set(CASES))
        self.assertEqual(len({r["output_sha256"] for r in self.rows.values()}), 25)
        self.assertEqual(len(set(self.saved["tools"]["compilers"].values())), 3)
        self.assertEqual(self.saved["fault"], "initial: expected 15 S 0110001101011100 1100010100100101, "
                         "got '15 S 0110101101011100 1100010100100101'")

    def test_model_boundaries(self):
        refs = {d: expected(d) for d in {d for d, _ in CASES}}
        for (d, variant), row in self.rows.items():
            ebr = d >= 256 and not variant.startswith("default")
            self.assertEqual("distributed" in row, ebr)
            if ebr:
                native = row["native"]
                self.assertEqual(native["mapped"]["DP16KD"], 4)
                self.assertEqual(native["packed"]["DP16KD"], 4)
                self.assertEqual(native["model"], "blackbox")
                self.assertNotIn("trace", native)
                self.assertNotIn("init_bits", native)
            result = row["distributed" if ebr else "native"]
            self.assertEqual(result["model"], "digital")
            self.assertNotIn("DP16KD", result["mapped"])
            self.assertEqual(result["mapped"]["TRELLIS_DPR16X4"], max(d, 16))
            self.assertEqual(result["packed"]["TRELLIS_RAMW"], max(d, 16))
            self.assertEqual(result["init_bits"], 16*d)
            self.assertEqual(result["trace"], refs[d])

    def test_same_outputs_and_samples_on_hx1k(self):
        other = json.loads((HERE.parent/"stage39b/results.json").read_bytes())
        self.assertEqual(other["compilers"], self.saved["tools"]["compilers"])
        for depth in DEPTHS:
            for variant in VARIANTS:
                ice = other["cases"][f"{depth}_{variant}"]
                ecp = self.rows[depth, variant]
                fmt = variant.split("_")[1]
                self.assertEqual(ecp["output_sha256"], ice["sha256"]["ram."+fmt])
                self.assertEqual(ecp.get("distributed", ecp["native"])["trace"], ice["trace"])

    def test_routed_endpoints(self):
        for row in self.rows.values():
            for key in ("native", "distributed"):
                if key not in row:
                    continue
                result = row[key]
                paths = result["sink_ps"]
                self.assertEqual(len(paths), 16)
                self.assertTrue(0 < min(paths) <= max(paths) < 40000)
                self.assertEqual(max(paths), paths[result["worst_bit"]])
                self.assertEqual(max(paths), sum(result["worst_arcs_ps"]))
                self.assertEqual(result["mapped"]["TRELLIS_FF"], result["packed"]["TRELLIS_FF"])
                if result["model"] == "blackbox":
                    self.assertEqual(result["launch"], "DP16KD")
                    self.assertTrue(result["launch_pin"].startswith(("DOA", "DOB")))
                else:
                    self.assertEqual((result["launch"], result["launch_pin"]), ("TRELLIS_FF", "Q"))

    def test_tradeoffs(self):
        for depth, expected in ((16, (132, 170)), (512, (4393, 4215))):
            base = self.rows[depth, "default_il"]["native"]
            opt = self.rows[depth, "forward_il"]
            opt = opt.get("distributed", opt["native"])
            self.assertEqual(tuple(r["packed"]["TRELLIS_COMB"] for r in (base, opt)), expected)
            self.assertLess(base["packed"]["TRELLIS_FF"], opt["packed"]["TRELLIS_FF"])
            self.assertLess(max(base["sink_ps"]), max(opt["sink_ps"]))
