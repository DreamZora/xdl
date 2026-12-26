"""Verify the archived public run without invoking a compiler."""
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from ...stage6a.oracle import _unique_object, vectors_text
from .check import named
from .runner import location, sources
from .workloads import workloads


HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(), object_pairs_hook=_unique_object)


def stimuli(rows):
    return sha256(vectors_text(SimpleNamespace(vectors=rows), checks=False).encode()).hexdigest()


class Archive(unittest.TestCase):
    def test_original_sources_and_observations(self):
        result = read(HERE / "results.json")
        self.assertFalse(result["quick"])
        root = HERE.parents[1]
        enc = read(root / "rle_fifo/results.json")
        window = read(root / "window/results.json")
        conv = read(root / "conv/results.json")
        original = {f"rle{d}": data["mapping"]["sources"] for d, data in enc["cases"].items()}
        original.update({case: {"Window.xdl": window["source"]} for case in window["designs"]})
        original["writeback"] = conv["sources"]
        tasks = {t.name: t for t in workloads()}
        self.assertEqual(result["designs"].keys(), tasks.keys())
        for name, task in tasks.items():
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                data = result["designs"][name]
                work = Path(tmp)
                command = task.build(work, Path(__file__))  # Only stage files. No process is run.
                self.assertEqual(sources(work), original[name])
                self.assertEqual(data["sources"], original[name])
                self.assertEqual(data["edges"], len(task.rows))
                self.assertEqual(data["inputs"], stimuli(task.rows))
                self.assertEqual(data["observed"], named(task.binding, task.rows, task.rows))
                self.check_faults(task, data, work, command[1])

    def check_faults(self, task, data, work, top):
        self.assertEqual(data["faults"].keys(), task.mutations.keys())
        if not task.mutations:
            return
        rows = task.fault_rows or task.rows
        self.assertEqual(data["fault_edges"], len(rows))
        self.assertEqual(data["fault_inputs"], stimuli(rows))
        for key, (file, old, _, expected) in task.mutations.items():
            hit = data["faults"][key]
            self.assertEqual(hit["injection"], location(work / file, re.escape(old)))
            full = hit["pins"]["key"]
            self.assertEqual(tuple(full[:len(expected)]), expected)
            if key == "tail_k":
                self.assertIsNone(hit["named"])
            elif key == "flag_bypass":
                n = {"rle1": 13, "rle3": 4}[task.name]
                self.assertEqual(hit["named"]["key"], [n, "after", "last_out", 1, 0])
            else:
                self.assertEqual(hit["named"]["key"], full)
            for record in (hit["pins"], hit["named"]):
                if record:
                    n, phase, pin, want, got = record["key"]
                    self.assertEqual(want, rows[n - 1][{"before": 2, "after": 1}[phase]][pin])
                    self.assertNotEqual(got, want)
                    self.assertEqual(record["driver"], location(work / top, rf"\bdrive +{pin}\b"))

    def test_paired_cost(self):
        cost = read(HERE / "cost.json")
        result = read(HERE / "results.json")
        self.assertEqual(cost["tools"], result["tools"])
        self.assertEqual(cost["columns"], ["pins_ns", "named_ns"])
        self.assertEqual(cost["pairs"].keys(), result["designs"].keys())
        for name, samples in cost["pairs"].items():
            self.assertEqual(len(samples), 101, name)
            for a, b in samples:
                self.assertTrue(type(a) is type(b) is int and min(a, b) > 0, name)
