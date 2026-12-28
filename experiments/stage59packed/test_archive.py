"""Check the actual failure signature, not just the synthesis status."""
import hashlib
import json
import unittest

from .__main__ import BENCH, CASES, CHECKS, HERE, MODEL, ROWS, SOURCE, digest, events, vectors


class Packed(unittest.TestCase):
    def test_history(self):
        report = json.loads((HERE / "results.json").read_bytes())
        self.assertEqual((report["source"], report["bench"], report["tools"]["model"]),
                         (digest(SOURCE), digest(BENCH), MODEL))
        self.assertEqual([(c["mode"], c["stages"]) for c in report["cases"]], CASES)
        for case in report["cases"]:
            depth, signed = case["stages"], case["mode"] == 2
            rows = list(vectors(signed, depth))
            self.assertEqual(len(rows), ROWS)
            self.assertEqual(hashlib.sha256("".join(rows).encode()).hexdigest(), case["vectors"])
            self.assertEqual(case["interpreter"], dict(engine="interpreter", events=CHECKS+1,
                                                        checked=CHECKS, status="ok"))
            self.assertEqual(case["plain"], dict(observations=CHECKS, zero=False,
                                                 cells={"$dff": 4, "$mul": 1, "$mux": 3}))
            self.assertEqual(case["keep"], dict(observations=CHECKS, zero=False,
                                                cells=dict(SB_DFF=depth*16, SB_DFFSR=32, SB_MAC16=1)))
            count = sum(bool(e[-1]) for e in events(rows))
            self.assertEqual(count, 195122)
            first = "ffe1" if signed else "1ee1"
            for tool in ("stock", "updated"):
                self.assertEqual(case[tool], dict(before_checks=CHECKS, observations=CHECKS,
                    zero=True, cells={}, mismatches=count, undriven_history=[16*depth-16, 16*depth-1],
                    first=f"DIFF {7+depth} after {first} 0000"))
