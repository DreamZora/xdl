"""Check archived inputs and compare unchanged hardware to independently saved stage 21."""
from hashlib import sha256
import json
from pathlib import Path
from unittest import TestCase

from xumi_tools.records import Catalog
from xumi_tools.records.connect import Plan
from ..stage21.cases import FIRST, intent


ROOT = Path("experiments/stage47b")


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


class Report(TestCase):
    def test_archived_evidence(self):
        report = json.loads((ROOT / "results.json").read_text())
        baseline = json.loads((ROOT.parent / "stage21/results.json").read_text())["projects"]
        self.assertTrue(report["hardware"])
        catalog = Catalog(ROOT / "records.json")
        self.assertEqual(report["catalog"], catalog.digest)
        self.assertEqual(set(report["projects"]), {"AxiLoop", "RoundRobinTx", "Mac2"})
        for name, current in report["projects"].items():
            old = baseline[name]
            self.assertEqual(current["sources"], old["inputs"])
            self.assertEqual(current["vectors"], old["vectors"])
            self.assertEqual(current["outputs"].keys(), old["outputs"].keys())
            for fmt, output in current["outputs"].items():
                for key in ("sha256", "bytes", "flops"):
                    self.assertEqual(output[key], old["outputs"][fmt][key])
                self.assertGreater(output["combinational"], 0)
            self.assertEqual(current["register_bits"], old["bits"])
            self.assertEqual(current["samples"], old["samples"])
            self.assertEqual(current["faults"]["first"], list(FIRST[name][1]))
            self.assertIn("#/checks/", current["faults"]["plan"])
            self.assertIn("expression at", current["faults"]["source"])
            contract = ROOT / (name + ".intent.json")
            self.assertEqual(json.loads(contract.read_text()), intent(name))
            self.assertEqual(current["intent"], digest(contract))
            plan = Plan(catalog, ROOT / (name + ".json"))
            self.assertEqual(current["plan"], plan.digest)
            self.assertEqual(current["members"], len(plan.wires))
            self.assertEqual(current["links"], len(plan.links))
            template = ROOT.parent / "stage21/templates" / (name + ".xum.in")
            self.assertEqual(current["template"], digest(template))
            expanded = plan._render(template.read_text())
            self.assertEqual(current["generated"], sha256(expanded.encode()).hexdigest())
        robin = report["projects"]["RoundRobinTx"]
        self.assertEqual(robin["audit"], baseline["RoundRobinTx"]["audit"])
        self.assertIn("got reset bit", robin["faults"]["control"])
        self.assertIn("missing independent check", robin["faults"]["omitted"])
        for name, expected in {"Pixel": 17, "Flags": 4, "One": 3, "Accept": 3}.items():
            codec = report["codecs"][name]
            self.assertEqual(codec["samples"], expected)
            self.assertEqual(codec["zero_cells"], ["sv", "v", "rtlil", "gates"])
            self.assertEqual(codec["sha256"], sha256(catalog.codec(name).encode()).hexdigest())
