"""Offline checks bind each result to the frozen oracles and source files."""
from hashlib import sha256
import json
import unittest

from . import address, cases
from .baseline import HERE, SOURCES, inventory, paired
from .device import vectors
from .runner import FAULTS, expected_products
from ..evidence import read_json
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..stage8a.tracking import FORMATS
from ..stage46h.runner import HERE as REF, REVISION
from ..syntax.verify_rtl import ROOT


def load(file):
    return json.loads((ROOT/HERE/file).read_bytes())


class Evidence(unittest.TestCase):
    def test_two_uses_and_all_pairs(self):
        data = {c.key: c for c in cases()}
        self.assertEqual(len(data), 40)
        self.assertEqual(sum(len(c.vectors) for c in data.values()), 8002)
        for a in range(1, 6):
            for b in range(1, 6):
                c = data[f"Products_A{a}_B{b}"]
                self.assertEqual({(p["a"], p["b"]) for p, _ in c.vectors},
                                 {(x, y) for x in range(1 << a) for y in range(1 << b)})
                for pins, y in c.vectors:
                    def signed(x, w):
                        return x - (1 << w) if x.bit_length() == w else x
                    x = pins["a"]
                    z = pins["b"]
                    self.assertEqual(y["unsigned_full"], x*z)
                    self.assertEqual(y["signed_full"], signed(x, a)*signed(z, b) % (1 << (a+b)))
        self.assertEqual(address()[1], dict(delivered=1024, cancelled=3, stalled=444, replaced=809))

    def test_library_rebuild(self):
        base = load("baseline.json")
        original = read_json(REVISION, REF/"results.json")["cases"]
        self.assertEqual(base["files"], inventory())
        self.assertEqual(base["traffic"], address()[1])
        self.assertEqual(set(base["rejected"]), set(SOURCES) | {"library-b66"})
        for key in SOURCES:
            self.assertIn("E_CALL:", base["rejected"][key])
        self.assertIn("E_CONSTRAINT:", base["rejected"]["library-b66"])
        self.assertEqual(set(base["cases"]), {case.key for case in paired()})
        for case in paired():
            row = base["cases"][case.key]
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual(set(row["cost"]), set(FORMATS))
            if case.name != "BlockAddress":
                for k, v in row.items():
                    self.assertEqual(v, original[case.key+"/group"][k])

    def test_full_replay(self):
        for archive in ("results.json", "optimized.json"):
            with self.subTest(archive=archive):
                self.check_report(load(archive))

    def check_report(self, report):
        self.assertEqual(report["files"], inventory())
        self.assertEqual(report["baseline"], digest(ROOT/HERE/"baseline.json"))
        positive = {case.key: case for case in cases()}
        self.assertEqual(set(report["cases"]), set(positive) | {"fault/"+f for f in FAULTS})
        for name, row in report["cases"].items():
            mutation = name.removeprefix("fault/") if name.startswith("fault/") else None
            case = positive[mutation.partition("-")[0] if mutation else name]
            self.assertEqual(row["samples"], len(case.vectors))
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual(set(row["cost"]), set(FORMATS))
            self.assertEqual(set(row["outputs"]), set(FORMATS))
            self.assertCountEqual(row["multipliers"], [list(t) for t in expected_products(case, mutation)])
            for cost in row["cost"].values():
                self.assertEqual(cost["flops"], case.state_bits)
                self.assertGreaterEqual(cost["depth"], 0)
            if mutation:
                sample, phase, pin, want, got = FAULTS[mutation][-1]
                self.assertEqual(phase, "after")
                self.assertEqual(case.vectors[sample-1][1][pin], want)
                self.assertNotEqual(want, got)
                self.assertEqual(row["first_difference"], list(FAULTS[mutation][-1]))
            else:
                self.assertIsNone(row["first_difference"])
            want = "detected" if mutation else "passed"
            self.assertEqual(row["engines"]["interpreter"], want)
            if max(case.outputs.values()) > 128:
                self.assertIn("E_TARGET:", row["engines"]["orc"])
            else:
                self.assertEqual(row["engines"]["orc"], want)

    def test_mapped_products(self):
        for name, cases in (("device.json", "results.json"), ("device-optimized.json", "optimized.json")):
            with self.subTest(archive=name):
                device = load(name)
                self.assertEqual(device["hashes"]["xdl"], load(cases)["tools"]["compiler"])
                self.check_device(device)

    def check_device(self, device):
        reference = read_json(REVISION, REF/"device.json")
        self.assertEqual(dict(device["hashes"], xdl=reference["hashes"]["xdl"]), reference["hashes"])
        self.assertEqual(len(device["cases"]), 23)
        for label, record in reference["cases"].items():
            self.assertEqual(device["cases"][label], record)
        for mode in ("signed", "unsigned"):
            expected = sha256(vectors(mode == "signed").encode()).hexdigest()
            for target in FORMATS:
                for option in ("dsp", "soft"):
                    item = device["cases"][f"{target}/{mode}/{option}"]
                    self.assertEqual(item["expected"], expected)
                    self.assertEqual(item["samples"], 65536)
                    self.assertEqual(bool(item["shape"]), target != "gates")
                    if option == "dsp" and target != "gates":
                        self.assertEqual(item["cells"], {"SB_MAC16": 1})
                        self.assertGreater(item["register_flags"], 0)
                    else:
                        self.assertNotIn("SB_MAC16", item["cells"])

    def test_optimized_pair_has_identical_non_gate_artifacts(self):
        old, new = (load(name)["cases"] for name in ("results.json", "optimized.json"))
        self.assertEqual(old.keys(), new.keys())
        for name, a in old.items():
            b = new[name]
            for k in ("samples", "vectors", "engines", "nodes", "first_difference", "multipliers"):
                self.assertEqual(a[k], b[k], (name, k))
            for fmt in ("sv", "v", "rtlil"):
                self.assertEqual(a["outputs"][fmt], b["outputs"][fmt], (name, fmt))
                self.assertEqual(a["cost"][fmt], b["cost"][fmt], (name, fmt))
        self.assertLess(new["Products_A65_B65"]["cost"]["gates"]["depth"],
                        old["Products_A65_B65"]["cost"]["gates"]["depth"])
        before, after = (load(name)["cases"] for name in ("device.json", "device-optimized.json"))
        for name, a in before.items():
            if not name.startswith("gates/"):
                self.assertEqual(a, after[name])
            else:
                self.assertEqual(a["expected"], after[name]["expected"])
