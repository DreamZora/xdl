"""Offline controls for the structural check and frozen measurements."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from ...baselines.runner import FORMATS
from ...example_history import ROOT
from ...stage6a.oracle import vectors_text
from .. import control
from .vectors import suite
from .verify import FAULTS, isolated


class Archive(unittest.TestCase):
    def test_structural_negatives(self):
        ports = dict(busy=dict(direction="input", bits=[2]), start=dict(direction="output", bits=[3]))
        invert = dict(type="$_NOT_", connections=dict(A=[2], Y=[3]))
        with self.assertRaisesRegex(ValueError, r"busy\[0\] -> start\[0\]"):
            isolated(dict(ports=ports, cells=dict(invert=invert)))
        with self.assertRaisesRegex(ValueError, "combinational path"):
            isolated(dict(ports=ports | dict(start=dict(direction="output", bits=[2])), cells={}))
        flop = dict(type="$_SDFF_PP0_", connections=dict(D=[2], Q=[3]))
        self.assertEqual(isolated(dict(ports=ports, cells=dict(ff=flop)))["paths"], 0)

    def test_archive(self):
        rows, coverage = suite()
        data = json.loads(Path(__file__).with_name("results.json").read_text())
        path = (ROOT / control.SOURCES[0]).with_suffix(".xdl")
        source = path.read_text()
        self.assertEqual(data["coverage"], coverage)
        self.assertEqual(data["vectors_sha256"], sha256(vectors_text(SimpleNamespace(vectors=rows)).encode()).hexdigest())
        self.assertEqual(data["mapping"]["sources"], {path.name: sha256(path.read_bytes()).hexdigest()})
        self.assertEqual(data["mapping"]["state_bits"], 201)
        self.assertEqual(set(data["engines"]), {"interpreter", "orc"})
        self.assertEqual(set(data["hardware"]), set(FORMATS))
        for record in data["hardware"].values():
            self.assertEqual(record["all"], dict(inputs=116, outputs=139, paths=0))
            self.assertEqual(record["axi"], dict(axi_input_bits=111, axi_output_bits=41, paths=0, registers=201))
            self.assertEqual(record["cells"], record["flops"] + record["combinational"])
            self.assertEqual(record["flops"], 201)
            self.assertEqual(record["depth"], 16)
        self.assertEqual(set(data["faults"]), set(FAULTS))
        for name, (file, old, _, first) in FAULTS.items():
            record = data["faults"][name]
            self.assertEqual(record["source"], Path(file).with_suffix(".xdl").name)
            self.assertEqual(source.count(old), 1)
            self.assertEqual(record["line"], source[:source.index(old)].count("\n")+1)
            self.assertEqual(tuple(record["first_difference"]), first)
            sample, edge, pin, want, got = first
            self.assertEqual(rows[sample-1][2 if edge == "before" else 1][pin], want)
            self.assertNotEqual(want, got)
            self.assertIn(f"drive {pin} =", source.splitlines()[record["diagnostic"][0]-1])
            self.assertEqual(set(record["hardware"]), set(FORMATS))
            for fmt, info in record["hardware"].items():
                self.assertNotEqual(info["sha256"], data["hardware"][fmt]["sha256"])
