"""Verify archived driver positions, pre/post observations and actual netlist identities."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..baselines.runner import FORMATS
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from . import HERE, TOPS
from .__main__ import recorded
from .faults import INVALID
from .proof import obligations
from .runner import matrix, prepare


def trace(case):
    samples = (dict(before=prev[0] if prev and i else None, after=after, sample=i+1)
               for i, (_, after, *prev) in enumerate(case.vectors))
    text = "".join(json.dumps(s, sort_keys=True, separators=(",", ":"))+"\n" for s in samples)
    return sha256(text.encode()).hexdigest()


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = recorded(legacy=True)
        cls.first = recorded(first=True)
        cls.final = recorded()

    def test_matrix(self):
        rows = self.final["rows"]
        entries = dict(matrix(False))
        self.assertEqual(len(rows), 56)
        self.assertEqual(set(rows), set(entries))
        self.assertEqual(sum(bool(x["mutation"]) for x in rows.values()), 24)
        for key, (case, variant, counts, change) in entries.items():
            row = rows[key]
            self.assertEqual(row["samples"], len(case.vectors))
            self.assertEqual(row["coverage"], counts)
            self.assertEqual(row["state"], case.state_bits)
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                cmd, changes = prepare(work, "xumi", case, variant, change)
                self.assertEqual(row["mutation"], changes)
                self.assertEqual(row["sources"],
                                 {str(p.relative_to(work)): digest(p) for p in work.rglob("*.xum")})
                lines = (work/cmd[1]).read_text().splitlines()
                for pin in case.outputs:
                    line, _ = row["drivers"][pin]
                    self.assertIn("drive "+pin, lines[line-1].replace(".", "_"))
            if change:
                expected = dict(status="detected", driver=row["drivers"][change[-1][2]])
            else:
                expected = dict(status="passed", samples=trace(case))
            self.assertEqual(row["engines"], dict(interpreter=expected, orc=expected))
            self.assertEqual(set(row["hardware"]), set(FORMATS))
            if case.name in TOPS:
                for hw in row["hardware"].values():
                    self.assertEqual(hw["ready_depth"], 1)

    def test_cost_and_compatibility(self):
        rows = self.final["rows"]
        self.assertEqual(set(self.old["rows"]), set(dict(matrix(True))))
        self.assertEqual(self.old["tools"], self.final["tools"])
        for key, original in self.old["rows"].items():
            self.assertEqual(rows[key], original)
            paired = rows[key.replace("/plain/", "/native/").replace("/compact/", "/native-compact/")]
            for field in ("state", "signature", "vectors", "coverage"):
                self.assertEqual(original[field], paired[field])
            if original["mutation"]:
                self.assertEqual(original["mutation"]["first_difference"],
                                 paired["mutation"]["first_difference"])
                continue
            for fmt in FORMATS:
                for field in ("flops", "combinational", "depth"):
                    self.assertEqual(original["hardware"][fmt][field], paired["hardware"][fmt][field])
        costs = rows["ClaimSet_N32/native/correct"]["hardware"]["sv"]
        compact = rows["ClaimSet_N32/native-compact/correct"]["hardware"]["sv"]
        self.assertEqual((costs["combinational"], costs["depth"]), (1189, 164))
        self.assertEqual((compact["combinational"], compact["depth"]), (445, 29))

    def test_diagnostics(self):
        self.assertEqual(self.final["rows"], self.first["rows"])
        before, after = self.first["rejected"], self.final["rejected"]
        self.assertEqual(set(before), set(INVALID))
        self.assertEqual(set(after), set(INVALID))
        self.assertEqual({k for k in after if before[k] != after[k]}, {"same-width", "index"})
        expected = {"direction": ("E_NAME", "src.data"), "argument": ("E_TYPE", "Bit"),
                    "missing": ("E_FIELD", "Span.bright"), "duplicate": ("E_DUP", "winner"),
                    "unpacked": ("E_TYPE", "named layout"), "variant": ("E_FIELD", "Contrast.Gradual"),
                    "index": ("E_NAME", "first[8]"), "same-width": ("E_TYPE", "Contrast.Flat")}
        for key, checks in expected.items():
            for fragment in checks:
                self.assertIn(fragment, after[key]["diagnostic"])

    def test_sat_outputs(self):
        for legacy in (True, False):
            report = json.loads((HERE/("proof-old.json" if legacy else "proof.json")).read_bytes())
            material = self.old if legacy else self.first
            self.assertEqual(report["program"], material["programs"]["compiler"])
            rows, checks = material["rows"], {}
            for key, mode in obligations(legacy):
                for fmt in ("gates", "rtlil"):
                    lhs, rhs = rows[key+"/plain/correct"], rows[key+"/"+mode]
                    checks[key+"/"+mode+"/"+fmt] = dict(
                        reference=lhs["hardware"][fmt]["sha256"],
                        trial=rhs["hardware"][fmt]["sha256"],
                        outcome="counterexample" if rhs["mutation"] else "reset+induction")
            self.assertEqual(report["checks"], checks)
            self.assertEqual(len(checks), 8 if legacy else 28)

    def test_mapping_inventory(self):
        records = json.loads((HERE/"provenance.json").read_bytes())
        self.assertEqual(set(records), {k for k in self.final["rows"]
                                        if "/native" in k and k.endswith("/correct")})
        counts = sum((Counter(x) for x in records.values()), Counter())
        self.assertEqual(counts, dict(signals=638, generated=169, calls=61, pins=63))
