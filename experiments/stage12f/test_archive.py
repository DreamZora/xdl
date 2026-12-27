"""Replay the reference schedules offline and cross-check archived hardware evidence."""

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ..baselines.runner import project
from ..conv.project import stage_sources
from ..round1.monitor.cases import IRQ
from ..round2.monitor.runner import sources
from ..stage6a.oracle import vectors_text
from ..stage8b.simulation.trace import stimuli
from . import bindings, cases
from .__main__ import validate


def vectors(rows):
    return sha256(vectors_text(SimpleNamespace(vectors=rows), checks=False).encode()).hexdigest()


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(Path(__file__).with_name("results.json").read_text())
        validate(cls.report)

    def test_sources_and_inputs(self):
        for name, spec in (("batch", cases.batch), ("irq", IRQ), ("conv", None)):
            with self.subTest(group=name), TemporaryDirectory() as tmp:
                work = Path(tmp)
                if spec:
                    project(work, None, spec)
                else:
                    stage_sources(work)
                self.assertEqual(sources(work), self.report[name]["sources"])
        rows = list(cases.batch.frames())
        self.assertEqual(self.report["batch"]["prefix"], cases.batch.audit(rows))
        for group, ref, binding in (("batch", rows, bindings.batches), ("irq", IRQ.suite()[0], bindings.irq),
                                    ("conv", cases.conv_rows(False), bindings.writeback)):
            with self.subTest(group=group):
                run = self.report[group]
                faulty = cases.conv_rows(True) if group == "conv" else ref
                self.assertEqual(run["inputs"], vectors(ref))
                self.assertEqual(run["fault_inputs"], vectors(faulty))
                self.assertEqual(run["fault_samples"], len(faulty))
                expected = binding(ref, ref)
                for coverage in run["coverage"].values():
                    self.assertEqual(coverage, expected)

    def test_old_and_new_differences(self):
        report = self.report["batch"]
        old = report["legacy"]
        self.assertEqual(old["sticky_false_positive"], [9, "after", "done", 1, 0])
        missed = {}
        for name, (_, _, _, first) in cases.batch.FAULTS.items():
            hit = report["faults"][name]
            self.assertEqual(hit["pins"], list(first))
            self.assertEqual(hit["stream"]["key"], hit["pins"])
            if old["pulse"][name] != hit["pins"]:
                missed[name] = old["pulse"][name]
        self.assertEqual(missed, {"permit": [2, "after", "part_ready", 0, 1],
                                  "ghost": [2, "before", "done", 0, 1], "leak": None})
        for name, key in cases.WRITEBACK.items():
            hit = self.report["conv"]["faults"][name]
            self.assertEqual(hit["pins"], list(key))
            self.assertEqual(hit["with_tiles"]["key"], hit["pins"])
            self.assertEqual(hit["write"] and hit["write"]["key"],
                             None if name == "tail_k" else hit["pins"])
        for name, (_, _, _, first) in cases.irq_mutations():
            hit = self.report["irq"]["faults"][name]
            self.assertEqual(hit["pins"], list(first))
            self.assertEqual(hit["trap"]["key"], hit["pins"])
            self.assertEqual(hit["legacy"]["key"], list(cases.IRQ_FAULTS[name][-1]))

    def test_known_bits(self):
        run = self.report["ram"]
        rows = cases.RAM.rows()
        self.assertEqual(run["sources"], {"Ram.xdl": sha256(cases.RAM.source().encode()).hexdigest()})
        self.assertEqual(run["inputs"], sha256(stimuli(rows).encode()).hexdigest())
        for name, (_, (value, known), masks, plain) in cases.RAM_FAULTS.items():
            result = run["faults"][name]
            self.assertEqual(result["plain"], list(plain))
            diff = result["bits"]
            self.assertEqual(diff["key"], [3, "after", "q", rows[2]["after"]["q"],
                                           dict(value=value, known=known)])
            self.assertEqual((diff["lost"], diff["gained"], diff["changed"]), masks)
