"""Reconstruct every expected pin sample without external simulators."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.project import digest, encoded, resolve
from ..stage30c.measure import load
from . import HERE, MUL, PIPE
from .hardware import READ, STATE, SYNTH, check, stimulus
from .project import generate


def trace(expected):
    lines = ["{event} {ready_in:x} {valid_out:x} {seq_out:04x} {y:02x}\n".format(event=n, **pins)
             for n, pins in enumerate(expected, 2)]
    return "".join(lines)


class Hardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = load(HERE/"hardware.json")
        cls.cases = cls.report["cases"]

    def test_full_replay(self):
        self.assertEqual(set(self.cases), {"original", "3", "4"})
        self.assertEqual(self.report["bench"], digest(HERE/"bench.sv"))
        self.assertEqual(self.report["synth"], SYNTH)
        with TemporaryDirectory() as tmp:
            for stages in (3, 4):
                work = Path(tmp)/str(stages)
                manifest = generate(work, stages)
                expected = stimulus(work)
                self.assertEqual(len(expected), 2*4377-1)
                log = trace(expected)
                check(log, expected)
                wanted = sha256(log.encode()).hexdigest()
                case = self.cases[str(stages)]
                self.assertEqual(case["sources"], {p: digest(work/p) for p in ("FixedPipe.xdl", "mul/Mul8.xdl")})
                self.assertEqual(case["parameters"], {"STAGES": stages})
                self.assertEqual(case["lock"], sha256(encoded(resolve(manifest).lock())).hexdigest())
                for name in (("original", "3") if stages == 3 else ("4",)):
                    row = self.cases[name]
                    self.assertEqual(row["events"], digest(work/"events.jsonl"))
                    self.assertEqual(row["samples"], len(expected))
                    self.assertEqual(row["formats"].keys(), READ.keys())
                    for fmt, hw in row["formats"].items():
                        with self.subTest(name=name, fmt=fmt):
                            self.assertEqual((hw["before"], hw["after"]), (wanted, wanted))
        self.assertEqual(self.cases["original"]["sources"], {p.name: digest(p) for p in (PIPE, MUL)})
        self.assertIsNone(self.cases["original"]["lock"])
        self.assertNotEqual(self.cases["3"]["lock"], self.cases["4"]["lock"])

    def test_resources(self):
        for name, case in self.cases.items():
            stages = 4 if name == "4" else 3
            for fmt, hw in case["formats"].items():
                with self.subTest(name=name, fmt=fmt):
                    self.assertEqual(hw["raw_bits"], STATE[stages])
                    counts = hw["counts"]
                    self.assertEqual(counts["flops"], 86 + (stages-3)*49)
                    self.assertEqual(counts["latches"], 0)
                    self.assertEqual(counts["comb_cells"], (486 if fmt == "gates" else 696) + (stages-3)*2)
                    self.assertEqual(counts["comb_levels"], {3: (31, 24), 4: (23, 21)}[stages][fmt == "gates"])

    def test_reject_partial_unknown_or_changed_sample(self):
        expected = [dict(ready_in=1, valid_out=0, seq_out=0, y=0)]
        for log in ("", "2 1 x 0000 00", "2 1 0 0000 01", "3 1 0 0000 00", "2 1 0 0000"):
            with self.subTest(log=log), self.assertRaises(ValueError):
                check(log, expected)
