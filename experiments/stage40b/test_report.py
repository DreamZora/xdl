"""Rebuild all expected pin trace digests offline, including each corrupted final sample."""
from hashlib import sha256
from itertools import product
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from xumi_tools.project import digest
from ..stage30c.measure import load
from . import HERE, OUTPUTS, reference, schedule
from .proof import FAULT, script
from .run import FAULTS, READ, SYNTH, check, decode, fault_target, inputs


def trace(expected, failure):
    lines = []
    for i, record in enumerate(expected, 1):
        row = record.copy()
        if failure and i == failure["event"]:
            for pin, (wanted, actual) in failure["differences"].items():
                if row[pin] != wanted:
                    raise ValueError("fault targets the wrong response")
                row[pin] = actual
        values = [f"{row[k]:0{n}x}" for k, n in zip(OUTPUTS, (1, 1, 4, 17, 1, 1, 1, 1), strict=True)]
        lines.append(f"{i} {' '.join(values)}\n")
    return "".join(lines)


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = schedule()
        cls.report = load(HERE/"results.json")

    def test_rebuild_pin_traces(self):
        self.assertEqual(self.report["synth"], SYNTH)
        self.assertEqual(len(self.report["cases"]), 8)
        for lag in (2, 3):
            expected, stats = reference(self.rows, lag)
            for fault in [None, *FAULTS]:
                row = self.report["cases"][f"{lag}-{fault or 'normal'}"]
                first = fault_target(self.rows, lag, fault)
                n = first["cycle"] if fault else len(self.rows)
                self.assertEqual((row["lag"], row["cycles"], row["first"]), (lag, n, first))
                self.assertEqual(row["stats"], None if fault else stats)
                with TemporaryDirectory() as tmp:
                    work = Path(tmp)/"runs"
                    inputs(work, self.rows[:n], lag, fault)
                    for name, value in row["files"].items():
                        if name != "map.json":
                            self.assertEqual(value, digest(work/name))
                log = trace(expected[:2*n], first)
                self.assertEqual(check(decode(log), expected[:2*n]), first)
                value = sha256(log.encode()).hexdigest()
                self.assertEqual(row["hardware"].keys(), READ.keys())
                for hw in row["hardware"].values():
                    self.assertEqual((hw["before"], hw["after"]), (value, value))

    def test_synthesized_state(self):
        for lag, core in [(2, 205), (3, 271)]:
            for fmt, hw in self.report["cases"][f"{lag}-normal"]["hardware"].items():
                counts = hw["counts"]
                self.assertEqual(counts["flops"], core+4*83+2*3+(lag+1)*17)
                self.assertEqual(counts["latches"], 0)
                self.assertEqual(counts["comb_cells"], 1396+int(fmt == "gates"))
                self.assertEqual(counts["comb_levels"], 17-lag)

    def test_bounded_claims_and_controls(self):
        results = load(HERE/"proofs.json")
        self.assertEqual(len(results), 36)
        self.assertEqual(sum(p["witness"] for p in results.values()), 12)
        for lag, fmt, assertion in product((2, 3), ("rtlil", "gates"), FAULT):
            for trigger, fault in (("cancel", "normal"), ("rst", "normal"), ("cancel", FAULT[assertion])):
                broken = fault != "normal"
                cmd = script(fmt, lag, trigger, assertion, broken)
                key = f"{lag}-{fault}-{fmt}-{trigger}-{assertion}"
                self.assertEqual(results[key], dict(script=sha256(cmd.encode()).hexdigest(), witness=broken))

    def test_incomplete_or_unknown_feedback_is_rejected(self):
        with self.assertRaises(ValueError):
            check([], [{}])
        with self.assertRaises(ValueError):
            list(decode("1 1 0 0000 0 x 0 1 0\n"))
