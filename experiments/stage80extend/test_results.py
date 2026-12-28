"""Audit the recorded data without external tools."""
import json
import unittest

from . import CASES, FORMATS, HERE, ROOT, digest, enlarged, fingerprint, oracle, words
from .__main__ import NEW, OLD


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_text())

    def test_unit(self):
        checks = self.data["checks"]
        self.assertEqual(set(checks), {"initial", "edited", *(f"{w}+{e}" for w, e in CASES)})
        for w, e in CASES:
            record = checks[f"{w}+{e}"]
            rows = [(bits, "0"*e+bits+bits[0]*e+bits) for bits in words(w)]
            self.assertEqual((record["total"], record["known"]), (len(rows), sum("x" not in b for b, _ in rows)))
            self.assertEqual(record["expected"], fingerprint(rows))
            self.assertEqual(record["cost"], {k: dict(flops=0, combinational=0, depth=0) for k in FORMATS})

    def test_holdout(self):
        for key, inputs, index in [("initial", oracle.vectors(), 46), ("edited", enlarged(), 76)]:
            check = self.data["checks"][key]
            self.assertEqual(check["vectors"], fingerprint(list(inputs)))
            self.assertEqual(check["wrong_sign_vector"], index)
            self.assertEqual(check["cost"][0], check["cost"][1])
            for path, sha in check["sources"].items():
                self.assertEqual(digest(HERE/path), sha)

    def test_lock(self):
        self.assertEqual((self.data["baseline"], self.data["compiler"]), (OLD, NEW))
        r = self.data["upgrade"]
        self.assertEqual((r["wrong_offset"], r["restored_offset"]), (128, 1920))
        self.assertNotEqual(r["changed"], r["artifacts"])
        self.assertEqual(r["states"], dict(old="rebuilt", move="rebuilt", rollback="reused"))
        self.assertEqual(r["failures"], {"stdlib/trial/XExtend.xdl": "E_LOCK", "reverse": "E_LOCK",
                         "E0": "E_PARAM", "W0": "E_PARAM", "too_wide": "E_CONSTRAINT", "unbound": "E_IMPORT"})
        for name, source in r["sources"].items():
            self.assertEqual(digest(ROOT/name), source)
            self.assertEqual(r["rc1_lock"]["imports"][name]["sha256"], source)

    def test_cost(self):
        projects = self.data["projects"]
        for project, a, b in (("fir", "direct", "only"), ("fir", "explicit", "library"),
                              ("video", "explicit", "library")):
            old, new = projects[project][a], projects[project][b]
            for field in ("events", "sim", "signature", "orc", "register_bits"):
                self.assertEqual(old[field], new[field])
            for fmt in FORMATS:
                for metric in ("combinational", "depth", "flops"):
                    self.assertEqual(old["hardware"][fmt][metric], new["hardware"][fmt][metric])
        self.assertEqual(projects["video"]["library"]["orc"], "E_TARGET: memory recent")
        self.assertEqual(projects["fir"]["zero_extend"]["first"][:3], [4, "after", "acc"])
