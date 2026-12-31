"""Reconstruct all six calls and cross-check the locked and unlocked artifacts."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage6a.oracle import vectors_text
from ...stage78lang.replay import digest, fingerprint
from ...stage80second import cases, source
from .. import ORIGINAL, prepare_snapshot
from . import ARMS, HERE, graph, second_input


class DirectProjects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous = second_input("results.json")
        cls.old = json.loads(cls.previous)
        cls.data = json.loads((HERE/"results.json").read_bytes())
        cls.locked = json.loads((HERE/"locks/results.json").read_bytes())
        cls.examples = {case.name: case for case, _ in cases()}

    def test_inputs(self):
        self.assertEqual(digest(HERE/"results.json"),
                         "92170b581d698df271e172f0188a36209aea7ab305f593c097586595fd5b34b2")
        self.assertEqual(self.data["previous"], sha256(self.previous).hexdigest())
        self.assertEqual(self.data["projects"].keys(), self.examples.keys())
        for key in ("tools", "identity"):
            self.assertEqual(self.data[key], self.old[key])
        with TemporaryDirectory() as temp:
            files = prepare_snapshot(ORIGINAL, Path(temp)/"candidate")
        self.assertEqual(self.data["library"], fingerprint(files))
        self.assertEqual(self.locked["library"], self.data["library"])
        for top, case in self.examples.items():
            row = self.data["projects"][top]
            self.assertEqual(row["arms"].keys(), set(ARMS))
            self.assertEqual(row["samples"], len(case.vectors))
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            for arm, result in row["arms"].items():
                lock = self.locked["projects"][top+"/"+arm]
                self.assertEqual(row["vectors"], lock["files"]["vectors.jsonl"])
                self.assertEqual(result["source"], sha256(source(top, arm).encode()).hexdigest())
                sources = {p: v for p, v in lock["files"].items() if p.endswith(".xdl")}
                for path in self.locked["lock"]["imports"]:
                    sources[path] = files[path.removeprefix("stdlib/")]
                self.assertEqual(result["files"], fingerprint(sources))

    def test_hardware(self):
        counts = {"Lane32": [4, 3, 7], "Cordic": [12, 5, 15]}
        for top, sizes in counts.items():
            prior = self.old["projects"][top]["arms"]
            for arm, size in zip(ARMS, sizes, strict=True):
                new = self.data["projects"][top]["arms"][arm]
                old = prior[arm]["baseline"]
                wrapper = prior[arm.replace("std-", "dual-")]["baseline"]
                self.assertEqual(new["engines"], dict(orc="passed", interpreter="passed"))
                self.assertEqual(new["instances"], size)
                self.assertEqual(new["widths"].keys(), graph(top, arm).keys())
                self.assertEqual(max(new["widths"].values()), new["max_width"])
                for key in ("max_width", "cost"):
                    self.assertEqual(new[key], old[key])
                    self.assertEqual(new[key], wrapper[key])
                self.assertEqual(new["cost"].keys(), {"sv", "v", "rtlil", "gates"})
                self.assertEqual({r["flops"] for r in new["cost"].values()}, {self.examples[top].state_bits})

    def test_reversion(self):
        for top, entry in self.data["projects"].items():
            for arm, result in entry["arms"].items():
                prior = self.old["projects"][top]["arms"][arm]["baseline"]
                lock = self.locked["projects"][top+"/"+arm]
                self.assertEqual(result["restored"], prior["netmap"])
                self.assertEqual(result["rc2_outputs"], prior["outputs"])
                for mode, name in (("upgrade", "XIndexValid"), ("rollback", "XMux")):
                    self.assertIn("E_STALE_MAP", result[mode])
                    self.assertIn(f'stdlib/std/{name}.xdl', result[mode])
                for fmt, old in result["rc2_outputs"].items():
                    self.assertNotEqual(result["outputs"][fmt], old)
                for fmt in ("sv", "v"):
                    self.assertEqual(lock["direct"]["artifacts"][fmt], result["outputs"][fmt])
                    self.assertEqual(lock["rc2"]["artifacts"][fmt], prior["outputs"][fmt])
