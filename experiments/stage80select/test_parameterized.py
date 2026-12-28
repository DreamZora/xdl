"""Audit every lane count and the common shapes from the earlier two experiments."""
import gzip
import json
import unittest

from ..stage78lang.replay import fingerprint
from . import HERE, Case
from .parameterized import ALL, LIBRARY, files, verify


class Parameterized(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pair = json.loads(gzip.decompress((LIBRARY/"results.json.gz").read_bytes()))
        cls.original = cls.pair["original"]
        cls.cases = cls.pair["cases"]

    def test_shape_inventory(self):
        baseline, guard = [json.loads((HERE/name).read_bytes()) for name in ("results.json", "guard.json")]
        self.assertEqual(self.pair["identity"], baseline["identity"])
        self.assertEqual(self.pair["faults"], baseline["faults"])
        self.assertEqual(self.pair["errors"].keys(), baseline["errors"].keys())
        self.assertEqual(self.pair["library"], files())
        self.assertEqual(self.original.keys(), self.cases.keys())
        wanted = {Case(n).key for n in range(1, 65)} | {Case(n, 5).key for n in range(1, 17)}
        self.assertEqual(self.cases.keys(), wanted | baseline["cases"].keys())
        self.assertEqual(len(ALL), len(self.cases))
        for case in ALL:
            self.assertIn(case.key, self.cases)
            if case.key in baseline["cases"]:
                self.assertEqual(self.original[case.key], baseline["cases"][case.key])
            verify(case, self.cases[case.key], self.original[case.key], guard["cases"].get(case.key))
        for label in ("missing-std", "missing-user", "private"):
            code = "E_VISIBILITY" if label == "private" else "E_IMPORT"
            self.assertIn(code, self.pair["imports"][label])

    def test_observations(self):
        for case in ALL:
            row = self.cases[case.key]
            vectors = [(bits, case.expect(bits)) for bits in case.inputs_text()]
            self.assertEqual(row["vectors"], fingerprint(vectors))
            self.assertEqual(row["rows"], len(vectors))
            self.assertEqual(row["known"], sum("x" not in b for b, _ in vectors))
            self.assertEqual(row["invalid"], sum("x" not in b and v[-1] == "0" for b, v in vectors))
            self.assertEqual(row["interpreter"], "checked")
            if case.w == 65:
                self.assertEqual(row["orc"], "E_TARGET/1040")
                continue
            self.assertEqual(row["orc"], "E_TARGET/136" if case == Case(16, 8) else "checked")
            pin = next(iter(case.outputs))
            trace = [{pin: v[:-1], "valid": v[-1]} for _, v in vectors]
            self.assertEqual(row["events"]["trace"], fingerprint(trace))

    def test_cost_exceptions(self):
        for fmt in ("sv", "v", "rtlil", "gates"):
            added = []
            for key, row in self.cases.items():
                if "hardware" not in row:
                    continue
                current = row["hardware"][fmt]["cost"]
                old = self.original[key]["hardware"][fmt]["cost"]
                self.assertLessEqual(current["depth"], old["depth"])
                difference = current["combinational"] - old["combinational"]
                if difference > 0:
                    self.assertTrue(key.startswith("Decode-"))
                    added.append(difference)
            self.assertEqual((len(added), max(added, default=0)), (0, 0) if fmt == "gates" else (25, 4))

    def test_dual(self):
        from ..stage78lang.replay import digest
        dual = json.loads(gzip.decompress((LIBRARY/"dual/results.json.gz").read_bytes()))
        self.assertEqual(dual["reference"], fingerprint(self.pair))
        for key in ("imports", "identity", "tools", "errors", "faults"):
            self.assertEqual(dual[key], self.pair[key])
        hashes = files()
        hashes["IndexValid.xdl"] = digest(LIBRARY/"dual/IndexValid.xdl")
        self.assertEqual(dual["library"], hashes)
        self.assertEqual(dual["cases"].keys(), self.cases.keys())
        cheaper = dict(sv=0, v=0, rtlil=0, gates=0)
        for case in ALL:
            row = dual["cases"][case.key]
            verify(case, row, self.original[case.key], self.cases[case.key])
            if case.w == 65:
                continue
            self.assertEqual(row["events"], self.cases[case.key]["events"])
            for fmt, data in row["hardware"].items():
                old = self.original[case.key]["hardware"][fmt]["cost"]
                candidate = data["cost"]
                for key in ("depth", "combinational", "flops"):
                    self.assertLessEqual(candidate[key], old[key], (case.key, fmt, key))
                cheaper[fmt] += candidate["combinational"] < old["combinational"]
        self.assertEqual(cheaper, dict(sv=60, v=60, rtlil=60, gates=74))
