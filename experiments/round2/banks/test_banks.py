from itertools import product
import unittest

from . import COUNTS, MANUAL, MODES, Group
from .oracle import rows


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
