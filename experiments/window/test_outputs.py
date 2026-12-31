import json
from pathlib import Path
import unittest

from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..stage8b.hardware.runner import TARGETS
from ..stage8b.simulation.runner import corpus_digest
from .__main__ import FAULTS, SOURCE
from .hardware import audit_banks, audit_gates, state
from .oracle import CASES, Case, coverage, model, stimuli


class OutputTests(unittest.TestCase):
    def test_coverage_and_digests(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertEqual(report["source"], digest(SOURCE))
        self.assertFalse(report["quick"])
        self.assertTrue(report["orc"])
        self.assertEqual(report["faults"].keys(), FAULTS.keys())
        self.assertEqual(set(report["designs"]), {c.name for c in CASES})
        for case in CASES:
            rows = list(model(case, stimuli(case)))
            result = report["designs"][case.name]
            expected = coverage(case, rows)
            self.assertEqual({k: result[k] for k in expected}, expected)
            self.assertEqual(result["corpus_sha256"], corpus_digest(SOURCE.read_text(), case.params, rows))
            self.assertEqual(result["state"], state(case))
            self.assertEqual(set(result["hardware"]), set(TARGETS))
            for target, item in result["hardware"].items():
                if target != "gates":
                    self.assertEqual(item["raw_cells"]["$mem_v2"], 2)
                else:
                    self.assertEqual(item["raw_flops"], sum(state(case).values()))
                    self.assertEqual(item["raw_cells"]["$_DFFE_PP_"], state(case)["storage"])
        for key, (old, new, diff) in FAULTS.items():
            result = report["faults"][key]
            self.assertEqual(set(result["hardware"]), set(TARGETS))
            self.assertEqual(result["first_difference"], list(diff))
            rows = list(model(CASES[0], stimuli(CASES[0])))
            self.assertEqual(result["corpus_sha256"],
                             corpus_digest(edit(SOURCE.read_text(), old, new), CASES[0].params, rows))

    def test_edits_and_hardware_use_the_same_outputs(self):
        result = json.loads(Path(__file__).with_name("results.json").read_text())
        cost = json.loads(Path(__file__).with_name("cost.json").read_text())
        self.assertEqual(cost["compiler"], result["compiler"])
        self.assertEqual(cost["sources"], {SOURCE.name: result["source"]})
        design = result["designs"][CASES[0].name]
        self.assertEqual(cost["samples"], design["samples"])
        for target, hardware in design["hardware"].items():
            run = cost["cold"][target]
            self.assertEqual((run["sha256"], run["bytes"]), (hardware["sha256"], hardware["bytes"]))
            self.assertEqual(len(run["ns"]), 11)
            self.assertTrue(min(run["peak_kib"]) > 0)
        self.assertEqual(set(cost["schedule"]), {"check", "replay", "fault", "repair"})
        for name in cost["schedule"]:
            for mode in ("cold", "warm"):
                self.assertEqual(len(cost["times_ns"][name][mode]), 101)
        first = cost["schedule"]["fault"]["diagnostic"]["event"]
        self.assertEqual([first[k] for k in ("index", "phase", "signal", "expected", "actual")],
                         [128, "after", "left", 6, 7])

    def test_two_distinct_arrays(self):
        case = Case(3, 3, 1)
        cells = {}
        for bank in ("recent", "older"):
            params = dict(MEMID=bank, WR_PORTS="1", RD_PORTS="1", RD_CLK_ENABLE="0",
                          SIZE="11", WIDTH="1", OFFSET="0", INIT="xxx", WR_CLK_ENABLE="1",
                          WR_CLK_POLARITY="1")
            pins = dict(WR_CLK=[5], RD_DATA=[8], WR_DATA=[9], WR_EN=[10])
            cells[bank] = dict(type="$mem_v2", parameters=params, connections=pins)
        module = dict(cells=cells, ports={"clk": dict(bits=[5])})
        audit_banks(case, module)
        cells["older"]["parameters"]["RD_PORTS"] = "10"
        with self.assertRaisesRegex(ValueError, "1R1W"):
            audit_banks(case, module)
        cells["older"] = cells["recent"]
        with self.assertRaisesRegex(ValueError, "line buffers"):
            audit_banks(case, module)

    def test_reject_shared_word(self):
        case = Case(3, 3, 1)
        nets, cells = {}, {}
        for i in range(6):
            key = "xumi$" + ("recent" if i < 3 else "older") + f"${i % 3}"
            nets[key] = dict(attributes={}, bits=[10+i])
            cells[key] = dict(type="$_DFFE_PP_", connections=dict(C=[5], Q=[10+i]))
        module = dict(netnames=nets, cells=cells, ports={"clk": dict(bits=[5])})
        audit_gates(case, module)
        nets["xumi$recent$0"]["bits"] = [13]
        with self.assertRaisesRegex(ValueError, "disjoint"):
            audit_gates(case, module)
