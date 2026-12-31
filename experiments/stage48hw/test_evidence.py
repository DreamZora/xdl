"""Rebuild the oracle inputs and audit the recorded checks without external tools."""
from hashlib import sha256
from itertools import product
import json
import unittest

from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from . import cases, shifts
from .runner import FAULTS, FORMATS, HERE, jobs
from .unknown import events, oracle, word

EVIDENCE = json.loads((ROOT/HERE/"results.json").read_bytes())


class Evidence(unittest.TestCase):
    def test_coverage(self):
        self.assertEqual(len(list(cases())), 30)
        self.assertEqual(sum(len(c.vectors) for c in cases()), 1346)
        for c in cases():
            if c.name != "Distance":
                continue
            w, k = c.params.values()
            if w <= 5:
                self.assertEqual([tuple(p.values()) for p, _ in c.vectors],
                                 list(product(range(2 ** w), range(2 ** k))))
            if k > 64:
                # A high-only distance must not wrap back to zero.
                self.assertIn((dict(data_in=1, amount=2 ** (k-1)),
                               dict(left=0, logical_right=0, signed_right=0)), c.vectors)
            for pins, after in c.vectors:
                n, x = pins["amount"], pins["data_in"]
                if n >= w:
                    self.assertEqual((after["left"], after["logical_right"]), (0, 0))
                    self.assertEqual(after["signed_right"], 2**w-1 if x >= 2**(w-1) else 0)
        self.assertEqual(shifts(5, 3, 1), (2, 2, 6))

    def test_evidence(self):
        rows = EVIDENCE["cases"]
        keys = set()
        rejections = 0
        for case, variant in jobs():
            key = case.key + "/" + variant
            keys.add(key)
            row = rows[key]
            self.assertEqual(row["samples"], len(case.vectors))
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual(set(row["outputs"]), set(FORMATS))
            self.assertEqual(set(row["cost"]), set(FORMATS))
            for cost in row["cost"].values():
                self.assertEqual(cost["flops"], 0)
                if case.name != "Distance" and variant == "candidate":
                    self.assertEqual((cost["combinational"], cost["depth"]), (0, 0))
            if variant == "library":
                self.assertEqual(row["engines"]["baseline"], "passed")
                self.assertEqual(row["cost"], rows[case.key + "/candidate"]["cost"])
            expected = "detected" if variant in FAULTS else "passed"
            self.assertEqual(row["engines"]["interpreter"], expected)
            if max(*case.outputs.values(), *case.inputs.values()) > 128:
                self.assertIn("E_TARGET: LLVM ORC", row["engines"]["orc"])
                rejections += 1
            else:
                self.assertEqual(row["engines"]["orc"], expected)
            self.assertEqual(row["first"], list(FAULTS[variant][-1]) if variant in FAULTS else None)
        self.assertEqual(keys, set(rows))
        self.assertEqual(rejections, 6)
        self.assertEqual(len(EVIDENCE["errors"]), 14)
        wide = [rows[f"Distance_W17_K{k}/candidate"] for k in (65, 129, 257)]
        self.assertEqual(len({r["nodes"] for r in wide}), 1)

    def test_ternary(self):
        rows = list(events())
        self.assertEqual(len(rows), 3 ** 7 + 8)
        self.assertEqual(len({pair for _, pair in rows[:-8]}), 3 ** 7)
        self.assertEqual(word(oracle(5, 7, 0, 14)), "xxx xxx 1xx 101101 111 110")
        self.assertEqual(word(oracle(5, 7, 8, 8)), "000 000 111 101101 111 110")
        result = EVIDENCE["unknown"]
        trace = "".join(word(oracle(*pair)) + "\n" for _, pair in rows)
        self.assertEqual(result["events"], len(rows))
        self.assertEqual(result["x_bits"], trace.count("x"))
        self.assertEqual(sha256(trace.encode()).hexdigest(), result["trace"])
        for key, folder in (("candidate", HERE), ("explicit", HERE/"library")):
            design = result["designs"][key]
            self.assertEqual(design["source"], digest(ROOT/folder/"Unknown.xum"))
            self.assertEqual(design["hw"], {
                fmt: dict(raw=result["trace"], mapped=result["trace"]) for fmt in FORMATS})
        self.assertEqual(result["designs"]["candidate"]["interpreter"],
                         result["designs"]["explicit"]["interpreter"])
