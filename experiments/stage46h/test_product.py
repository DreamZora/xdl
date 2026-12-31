"""Offline regression checks for the arithmetic, identities and recorded evidence."""
from hashlib import sha256
from itertools import product
import json
from unittest import TestCase

from . import products
from .__main__ import inventory, plans
from .device import vectors
from .runner import APPS, EX, FAULTS, FORMATS, HERE, source
from .sweep import widths
from ..stage6a.oracle import vectors_text
from ..syntax.verify_rtl import ROOT


def load(name):
    return json.loads((ROOT/HERE/name).read_text())


def repeat_sum(p, q):
    total = sum(p for _ in range(abs(q)))
    return -total if q < 0 else total


class Arithmetic(TestCase):
    def test_unsigned_and_signed(self):
        total = 0
        for a, b in product(range(1, 6), repeat=2):
            rows = products(a, b).vectors
            self.assertEqual(len(rows), 1 << (a+b))
            for i, (pins, outputs) in enumerate(rows):
                x, y = divmod(i, 1 << b)
                self.assertEqual(pins, dict(a=x, b=y))
                p = (x ^ (1 << (a-1))) - (1 << (a-1))
                q = (y ^ (1 << (b-1))) - (1 << (b-1))
                self.assertEqual(outputs["signed_full"], repeat_sum(p, q) & ((1 << (a+b))-1))
                self.assertEqual(outputs["unsigned_full"], repeat_sum(x, y))
                total += 1
        self.assertEqual(total, 3844)

    def test_extremes(self):
        for w in (8, 17, 32, 64, 65):
            rows = {(p["a"], p["b"]): out for p, out in products(w, w).vectors}
            edge = 1 << (w-1)
            mask = 2*edge-1
            self.assertEqual(rows[mask, mask]["unsigned_full"], (1 << (2*w))-(1 << (w+1))+1)
            self.assertEqual(rows[mask, mask]["signed_full"], 1)
            self.assertEqual(rows[edge, mask]["signed_full"], edge)
            self.assertEqual(rows[edge, edge]["signed_full"], 1 << (2*w-2))

    def test_application_edits(self):
        for sources in APPS.values():
            old = source(sources[-1]).decode()
            new = source(EX/sources[-1].name).decode()
            self.assertEqual(new, "import std.product as P\n\n"+old.replace(" = Mul8(", " = P.XSignedProduct("))


class Evidence(TestCase):
    def test_archives_match_the_recorded_revision(self):
        for name in ("results.json", "device.json", "sweep.json", "ternary.json"):
            with self.subTest(report=name):
                self.assertEqual((ROOT/HERE/name).read_bytes(), source(HERE/name))

    def test_matrix(self):
        report = load("results.json")
        self.assertEqual(report["files"], inventory())
        self.assertEqual(len(report["refusals"]), 9)
        cases = report["cases"]
        self.assertEqual(len(cases), 42)
        for case, variant in plans():
            row = cases[case.key+"/"+variant]
            self.assertEqual(row["samples"], len(case.vectors))
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual(set(row["cost"]), set(FORMATS))
            self.assertEqual(set(row["outputs"]), set(FORMATS))
            fault = variant == "fault"
            self.assertEqual(row["first_difference"], list(FAULTS[case.key][-1]) if fault else None)
            status = "detected" if fault else "passed"
            self.assertEqual(row["engines"]["interpreter"], status)
            if case.params.get("A") == 65:
                self.assertIn("E_TARGET", row["engines"]["orc"])
            else:
                self.assertEqual(row["engines"]["orc"], status)
            if not fault:
                for cost in row["cost"].values():
                    self.assertEqual(cost["flops"], case.state_bits)
                    self.assertGreaterEqual(cost["depth"], 1)

    def test_sweep(self):
        report = load("sweep.json")
        log = sha256()
        total = checked = 0
        refused = set()
        for a, b in widths():
            case = products(a, b)
            log.update(f"{a},{b}\n".encode() + vectors_text(case).encode())
            total += len(case.vectors)
            if a <= 64 and a+b <= 128:
                checked += len(case.vectors)
            else:
                refused.add(f"{a}x{b}")
        self.assertEqual(log.hexdigest(), report["vectors"])
        self.assertEqual(report["cases"], len(widths()))
        self.assertEqual(report["samples"], total)
        self.assertEqual(report["orc_samples"], checked)
        self.assertEqual(set(report["refused"]), refused)
        self.assertLessEqual(report["files"].items(), inventory().items())

    def test_device(self):
        report = load("device.json")
        self.assertEqual(report["hashes"]["bench"], sha256(source(HERE/"bench.sv")).hexdigest())
        self.assertEqual(len(report["cases"]), 7)
        expected = {mode: sha256(vectors(mode == "signed").encode()).hexdigest()
                    for mode in ("signed", "unsigned")}
        for key, row in report["cases"].items():
            kind, mode, target = key.split("/")
            self.assertEqual(row["samples"], 65536)
            self.assertEqual(row["expected"], expected[mode])
            self.assertEqual(row["multipliers"], int(kind == "verilog"))
            if kind == "verilog" and target == "dsp":
                self.assertEqual(row["cells"], {"SB_MAC16": 1})
            else:
                self.assertEqual(set(row["cells"]), {"SB_LUT4", "SB_CARRY"})

    def test_ternary(self):
        from .ternary import PATTERNS, consensus, losses
        expected = [consensus(p) for p in PATTERNS]
        self.assertEqual(expected[PATTERNS.index("00100x")], "00000x00000x")
        self.assertEqual(losses(expected, expected), [0, 0])
        # Turning an unknown bit into a known zero conflicts with some concrete input.
        with self.assertRaisesRegex(ValueError, "unsound"):
            losses(expected, [v.replace("x", "0") for v in expected])
        report = load("ternary.json")
        self.assertEqual(report["samples"], 729)
        self.assertLessEqual(report["files"].items(), inventory().items())
        self.assertEqual(set(report["formats"]), set(FORMATS))
        for key, row in report["formats"].items():
            if key == "gates":
                self.assertEqual(row["changed"], 0)
                self.assertEqual(row["raw_lost"], row["mapped_lost"])
            else:
                self.assertEqual(row["changed"], 519)
                self.assertEqual(row["first"][0]["inputs"], "00100x")
