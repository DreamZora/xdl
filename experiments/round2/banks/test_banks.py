from itertools import product
import json
from pathlib import Path
import unittest

from . import COUNTS, MANUAL, MODES, Group
from .oracle import rows
from .runner import FAULTS, TARGETS, design, digest


class Banks(unittest.TestCase):
    def test_expansion(self):
        self.assertEqual(Group(3, "chain").source().encode(), MANUAL.read_bytes())
        for n in (0, -1, "wb", True, 9):
            with self.assertRaises(ValueError):
                Group(n, "tree")
        for n, mode in product(COUNTS, MODES):
            self.assertEqual(Group(n, mode).source().count("inst b"), n)

    def test_input_and_oracle(self):
        for n in COUNTS:
            fixed, chain, tree = [rows(Group(n, mode)) for mode in MODES]
            self.assertEqual(tree, chain)
            self.assertEqual([r["inputs"] for r in fixed], [r["inputs"] for r in tree])
            for a, b in zip(fixed, chain, strict=True):
                self.assertEqual(a["after"]["lanes"], b["after"]["lanes"])
            pairs = set()
            for r in chain:
                p = r["inputs"]
                if p["we"] and p["re"] and not p["rst"]:
                    pairs.add((p["rb"], p["wb"], p["ra"], p["wa"]))
            self.assertEqual(len(pairs), 16*(1 << (2*n.bit_length())))

    def test_fault_prefix(self):
        trace = rows(Group(3, "chain"))
        self.assertEqual([r["after"]["tap"]["value"] for r in trace[10:15]],
                         [32, 16, 85, 0, 85])
        self.assertEqual(trace[10]["after"]["lanes"]["value"], 0x302010)
        self.assertEqual(trace[12]["after"]["lanes"]["value"], 0x302055)

    def test_mask_collision(self):
        trace = rows(Group(3, "chain"))
        self.assertEqual(trace[20]["inputs"]["mask"], 15)
        self.assertEqual(trace[20]["after"]["lanes"]["value"], 0x312105)
        self.assertEqual(trace[21]["after"]["lanes"]["value"], 0x312108)

    def test_archived_inventory(self):
        result = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertTrue(result["hardware"])
        self.assertEqual(result["orc"], "E_TARGET")
        self.assertEqual(set(result["rejected"]), {"second_read", "signal_parameter"})
        groups = [Group(n, mode) for n, mode in product(COUNTS, MODES)]
        self.assertEqual(set(result["configs"]), {g.name for g in groups})
        self.assertEqual(set(result["faults"]), set(FAULTS))
        for g in groups:
            self.check_report(g, None, result["configs"][g.name])
        for name, report in result["faults"].items():
            self.check_report(Group(3, "chain"), name, report)

    def check_report(self, g, fault, report):
        source, ram, expected = design(g, fault)
        vector = rows(g)
        self.assertEqual((report["n"], report["mode"]), (g.n, g.mode))
        self.assertEqual(report["source_sha256"], digest(source))
        self.assertEqual(report["ram_sha256"], digest(ram))
        self.assertEqual(report["source_lines"], len(source.splitlines()))
        self.assertEqual(report["instances"], {f"b{i}": 8+2*i for i in range(g.n)})
        self.assertEqual(report["samples"], len(vector))
        self.assertEqual(report["vectors_sha256"], digest(json.dumps(vector, sort_keys=True)))
        self.assertEqual(report["first_difference"], list(expected) if fault else None)
        self.assertEqual(set(report["hardware"]), set(TARGETS))
        for target, result in report["hardware"].items():
            self.assertEqual(len(result["sha256"]), 64)
            self.assertEqual(result["mapped"]["flops"], 32*g.n)
            raw = result["raw"]
            self.assertEqual(raw["output_flops"], 8*g.n)
            if target == "gates":
                self.assertEqual(raw["enabled_data_flops"], 24*g.n)
            else:
                for count in ("memory_cells", "reads", "writes"):
                    self.assertEqual(raw[count], g.n)
