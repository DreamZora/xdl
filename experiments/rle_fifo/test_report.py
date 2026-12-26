"""Recompute input hashes and compare the archived results without an HDL toolchain."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from .oracle import DEPTHS, suite
from .runner import DIFFERENCES, TARGETS, pointer_bits, spec


class Report(unittest.TestCase):
    def test_evidence(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertFalse(report["quick"])
        self.assertEqual(set(report["cases"]), set(map(str, DEPTHS)))
        self.assertEqual(len(bytes.fromhex(report["tools"]["compiler"])), 32)
        for d in DEPTHS:
            rows, phases = suite(d)
            entry = report["cases"][str(d)]
            self.assertEqual(entry["edges"], len(rows))
            self.assertEqual(entry["phases"], phases)
            text = vectors_text(SimpleNamespace(vectors=rows))
            self.assertEqual(entry["vectors_sha256"], sha256(text.encode()).hexdigest())
            self.assertEqual(entry["mapping"]["sources"],
                             {Path(p).name: digest(ROOT / p) for p in spec(d).SOURCES})
            self.assertEqual(set(entry["hardware"]), set(TARGETS))
            self.assertEqual(set(entry["faults"]), {k for k, v in DIFFERENCES.items() if d in v})
            for name, failure in entry["faults"].items():
                diff = tuple(failure["first_difference"])
                self.assertEqual(diff, DIFFERENCES[name][d])
                n, phase, pin, expected, actual = diff
                self.assertNotEqual(expected, actual)
                self.assertEqual(rows[n-1][2 if phase == "before" else 1][pin], expected)
            self.assertEqual(entry["array_bits"], d * 17)
            self.assertEqual(entry["state_bits"], {0: 34, 1: 54, 3: 91}[d])
            for t in TARGETS:
                stats = entry["hardware"][t]
                self.assertEqual(len(bytes.fromhex(stats["sha256"])), 32)
                self.assertGreater(stats["cells"], stats["flops"])
                # Only the archived tool version is held to these pointer counts.
                extra = 2 if d == 3 and t != "gates" else 0
                if d:
                    bits = 2 if d == 3 else 0
                    self.assertEqual(stats["pointers"], dict(head=bits, tail=bits,
                                                             extra_read_address=extra))
                self.assertEqual(stats["flops"], entry["state_bits"] + extra - 2*(d == 1))

    def test_read_pointer_alias(self):
        cells = {n: dict(type="$_DFF_P_", connections=dict(Q=[n])) for n in (2, 3, 4)}
        names = {"queue.head": dict(bits=[2, 3]), "queue.tail": dict(bits=["0"]),
                 r"$\queue.cells$rdreg[0]$q": dict(bits=[2, 4])}
        self.assertEqual(pointer_bits(dict(cells=cells, netnames=names)),
                         dict(head=2, tail=0, extra_read_address=1))
