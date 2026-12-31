"""Offline checks. No compiler, firmware toolchain, or EDA process required."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..baselines import cordic
from ..stage8a.tracking import DIRECT, FORMATS
from . import check
from .models import FAULTS, design
from .tracking import remove_aliases


class Replay(unittest.TestCase):
    def setUp(self):
        self.result = check.load("results")

    def test_source_trace_and_cost(self):
        check.verify(self.result)
        for key, variants in check.VARIANTS.items():
            group = self.result[key]
            for fmt in FORMATS:
                original, final = [group[v]["outputs"][fmt] for v in (variants[0], variants[-1])]
                for field in ("comb_cells", "comb_levels", "flops"):
                    self.assertEqual(original[field], final[field], (key, fmt, field))
        for fmt in FORMATS:
            cost = [self.result["cpu"][v]["outputs"][fmt]["comb_cells"]
                    for v in check.VARIANTS["cpu"]]
            self.assertEqual([n-cost[0] for n in cost], [0, 106 if fmt == "gates" else 107, 24, 0])

    def test_firmware_coverage(self):
        cpu = check.load("baseline")["cpu"]["model"]
        self.assertEqual(len(cpu["programs"]), 5)
        self.assertEqual(len(cpu["instructions"]), 38)
        self.assertEqual(sum(cpu["instructions"].values()), 451)
        runs = cpu["runs"].values()
        self.assertEqual(len(runs), 36)
        self.assertEqual(sum(r["samples"] for r in runs), 8044)
        self.assertEqual(sum(r["commits"] for r in runs), 927)
        self.assertEqual([sum(r["stalls"][i] for r in runs) for i in range(2)], [1388, 1487])

    def test_phase_and_rotation(self):
        with TemporaryDirectory() as tmp:
            case, info = design("dsp", Path(tmp), None)
        self.assertEqual(info, check.load("baseline")["dsp"]["model"])
        self.assertEqual((info["samples"], info["accepted"], info["completions"]), (5245, 301, 298))
        n, _, pin, expected, _ = FAULTS["dsp"]
        self.assertEqual(case.vectors[n-1][1][pin], expected)
        self.assertEqual(info["iterations"], cordic.STEPS)

    def test_engines_and_mapping(self):
        engines, compare = check.load("engines"), check.load("compare")
        self.assertEqual(self.result["compiler"], engines["interpreter"])
        self.assertEqual(self.result["compiler"], compare["old"])
        for key, variants in check.VARIANTS.items():
            for variant in variants:
                row = self.result[key][variant]
                expected = dict(row["sim"], sources=row["mapping"]["sources"], fault=row["fault"]["sim"])
                self.assertEqual(engines[key][variant], expected)
                for bad in (False, True):
                    report = row["fault"] if bad else row
                    pair = compare[key][variant + ("-bad" if bad else "")]
                    self.assertEqual(pair["outputs"], {k: report["outputs"][k]["sha256"] for k in FORMATS})
                    self.assertEqual(pair["generated"], report["mapping"].get("generated", 0))
                    self.assertEqual(pair["removed"], dict.fromkeys(DIRECT, pair["generated"]))
                    self.assertEqual(pair["remaining"], dict.fromkeys(DIRECT, 0))
                    self.assertEqual(pair["old_map"] == pair["fixed_map"], variant == "explicit")
            for fmt in DIRECT:
                self.assertEqual(sum(r["removed"][fmt] for r in compare[key].values()),
                                 210 if key == "cpu" else 17)

    def test_whole_transition_proofs(self):
        proof = check.load("proof")
        self.assertEqual(proof["compiler"], check.load("compare")["fixed"])
        for key, variants in check.VARIANTS.items():
            registers = proof[key]["explicit"]["registers"]
            mapping = self.result[key]["explicit"]["mapping"]
            self.assertEqual((len(registers), sum(registers.values())),
                             (mapping["registers"], mapping["state_bits"]))
            for variant in variants:
                for bad in (False, True):
                    row = self.result[key][variant]
                    measured = row["fault"] if bad else row
                    relation = proof[key][variant + ("-bad" if bad else "")]
                    self.assertEqual(relation["sv"], measured["outputs"]["sv"]["sha256"])
                    if bad or variant != "explicit":
                        self.assertEqual(relation["relation"], "counterexample" if bad else "equivalent")
        self.assertEqual(proof["cpu"]["factored"]["isolated"], proof["cpu"]["explicit"]["isolated"])
        self.assertEqual(proof["dsp"]["direct"]["isolated"], proof["dsp"]["explicit"]["isolated"])

    def test_unequal_alias_is_an_error(self):
        name = "xumi$repeat$9"
        wire = dict(source={"line": 5}, msb=1, lsb=0)
        sig = dict(wire, gates={"line": 50}, rtlil={"line": 40})
        nets = {fmt: {"wires": {name: dict(wire, line=sig[fmt]["line"])}} for fmt in DIRECT}
        nets["rtlil"]["wires"][name]["line"] += 1
        with self.assertRaisesRegex(ValueError, "conflicting generated wire"):
            remove_aliases({"Top": {"signals": {name: sig}, "netlists": nets}})

    def test_bad_fault(self):
        self.result["cpu"]["shared"]["fault"]["sim"]["first_difference"][1] = "before"
        with self.assertRaisesRegex(ValueError, "lost sensitivity"):
            check.verify(self.result)

    def test_missing_sample(self):
        self.result["dsp"]["direct"]["outputs"]["gates"]["mapped"] -= 1
        with self.assertRaisesRegex(ValueError, "incomplete replay"):
            check.verify(self.result)

    def test_corrupt_area(self):
        self.result["cpu"]["factored"]["outputs"]["sv"]["comb_cells"] -= 1
        with self.assertRaisesRegex(ValueError, "inconsistent combinational cost"):
            check.verify(self.result)
