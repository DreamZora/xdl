"""Check the frozen observation archive without a compiler, EDA tools or target/."""
from collections import Counter
from copy import deepcopy
import json
import unittest

from . import HERE, OLD, WIDTHS, replace, require, vectors
from .__main__ import BAD, FAULTS, RC1
from .replay import compare, digest, fingerprint, legacy


def validate(data, historical):
    require(data["identity"]["compiler"] == RC1, "wrong compiler")
    require((data["identity"]["library"]["trial/XMaskMerge.xdl"] == OLD) == historical,
            "wrong library")
    require(set(data["cases"]) == {f"{name}-{w}" for w in WIDTHS for name in ("Compose", "Masked")},
            "incomplete width matrix")
    for name in ("Compose", "Masked"):
        for w in WIDTHS:
            row = data["cases"][f"{name}-{w}"]
            rows, counts = vectors(name, w)
            fault = historical and name == "Masked"
            want = legacy(rows) if fault else [bits for _, bits in rows]
            require(row["events"] == len(rows) and row["coverage"] == counts and
                    row["independent"] == fingerprint(rows) and
                    row["source"] == digest(HERE/(name+".xdl")), (name, w, "inputs"))
            require(row["status"] == ("contract_failed" if fault else "passed") and
                    row["differences"] == compare(rows, want) and
                    row["outputs"] == dict.fromkeys(("interpreter", "sv", "v"), fingerprint(want)),
                    (name, w, "observations"))
    require(set(data["rejected"]) == set(BAD) and set(data["mutants"]) == set(FAULTS),
            "omitted negative checks")
    for key, (_, _, diag) in BAD.items():
        require(data["rejected"][key].startswith(f"Compose.xdl:{diag}:"), key)
    for key, (_, _, pin, event, want, got) in FAULTS.items():
        item = data["mutants"][key]
        diff = item["differences"][pin]
        require((diff["first"], diff["expected"], diff["observed"]) == (event, want, got) and
                set(item["outputs"]) == {"interpreter", "sv", "v"} and
                len(set(item["outputs"].values())) == 1, key)


class Frozen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"rc1.json").read_bytes())

    def test_legacy(self):
        validate(self.data, True)
        rows = [self.data["cases"][f"Masked-{w}"] for w in WIDTHS]
        self.assertEqual(sum(row["events"] for row in rows), 3864)
        self.assertEqual(sum(row["differences"]["library_value"]["events"] for row in rows), 22)
        self.assertEqual(sum(row["differences"]["library_value"]["bits"] for row in rows), 580)
        flags = sum((Counter(row["coverage"]) for row in rows), Counter())
        self.assertEqual([flags[f"changed_{bit}"] for bit in "01x"], [3072, 784, 8])

    def test_same_program_with_repaired_library(self):
        fixed = json.loads((HERE/"fixed.json").read_bytes())
        validate(fixed, False)
        merged = "trial/XMaskMerge.xdl"
        expected = deepcopy(self.data)
        expected["identity"]["library"][merged] = (
            "1544c3dca817dd8172125788671f174122394596e2fa73e4db2c7a5a8980dfdf")
        for w in WIDTHS:
            name = f"Masked-{w}"
            for key in ("differences", "outputs", "rtl", "status"):
                replacement = fixed["cases"][name][key]
                self.assertNotEqual(expected["cases"][name][key], replacement)
                expected["cases"][name][key] = replacement
        self.assertEqual(expected, fixed)

    def test_minimal(self):
        rows, _ = vectors("Masked", 1)
        file = [json.loads(line)["inputs"] for line in (HERE/"one.jsonl").read_text().splitlines()]
        self.assertEqual(file, [row for row, _ in rows[:2]])
        self.assertEqual(replace("x", "1", "1"), ("1", "x"))
        self.assertEqual(replace("x", "1", "0"), ("x", "0"))
        self.assertEqual(replace("1x", "01", "11"), ("01", "1"))

    def test_zero_and_equal_are_observed(self):
        rows, counts = vectors("Compose", 3)
        self.assertTrue(all(counts[k] > 0 for k in ("mode_11", "mode_1x", "mode_xx", "approved_0",
                                                   "approved_x", "partial", "recovered_by_shift")))
        self.assertEqual(rows[0][1]["first_mode"], "0")
        self.assertEqual(rows[0][1]["approved"], "x")
        self.assertEqual(rows[3][1]["shifted"], "111")
        self.assertEqual(rows[3][1]["product"], "000001")

    def test_lost_replay_or_fault(self):
        for key, change in (
            ("Masked-1", lambda row: row.update(status="passed")),
            ("Compose-3", lambda row: row["outputs"].pop("v")),
            ("Compose-1", lambda row: row.update(events=row["events"]-1)),
        ):
            data = deepcopy(self.data)
            change(data["cases"][key])
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(data, True)
