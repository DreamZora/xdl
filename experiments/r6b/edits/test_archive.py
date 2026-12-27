"""Check the four swap workloads without invoking the compiler or EDA tools."""
import json
from pathlib import Path
import unittest

from ...r5.edits import fingerprint, rebuild, sources
from ...r5.edits.__main__ import project
from ...stage7d.long_session import encode
from . import NEW, OLD, swap
from .__main__ import BASELINE, CASES, replacement
from .faults import PIPE, mutate


class TestArchive(unittest.TestCase):
    def test_all_swaps(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        projects = report["projects"]
        baseline = json.loads(BASELINE.read_text())["projects"]
        self.assertEqual(set(projects), set(CASES))
        local = report["local"]
        self.assertEqual((local["sample"], local["signal"], local["actual"]), (16, "req_valid", 0))
        for label in CASES:
            with self.subTest(label=label):
                bus = label.split("-")[0]
                entry = projects[label]
                original, pipe = entry["original"], entry["pipe"]
                self.assertEqual({k: v for k, v in original.items() if k != "core"}, baseline[label])
                self.assertEqual(original["core"]["signature_sha256"], pipe["core"]["signature_sha256"])
                self.assertEqual(original["images"], pipe["images"])
                for key in ("ir", "sv", "v", "map"):
                    self.assertNotEqual(original["outputs"][key], pipe["outputs"][key])
                a, old, _ = project(label)
                b, files, events = replacement(label)
                self.assertEqual(entry["changes"], swap(bus, old, files, a.graph, b.graph))
                self.assertEqual(pipe["events_sha256"], events)
                self.assertEqual(pipe["samples"], b.samples)
                self.assertEqual(pipe["manifest_sha256"], fingerprint(files["project.json"]))
                self.assertEqual(pipe["vectors_sha256"], fingerprint(files["vectors.jsonl"]))
                hashes = {name: fingerprint(text) for name, text in sources(files).items()}
                self.assertEqual(pipe["structure"]["sources_sha256"], fingerprint(encode(hashes)))

                steps = entry["switches"]
                self.assertEqual(steps["original"]["width"], steps["restore"]["width"])
                for name, prev, tree, case, core in (("original", {}, old, a, OLD),
                                                    ("pipe", old, files, b, NEW),
                                                    ("restore", files, old, a, OLD)):
                    step = steps[name]
                    changed = rebuild(prev, tree, case.graph)
                    self.assertEqual(step["rebuilt"], sorted(changed))
                    self.assertEqual(step["reused"], len(case.graph)-len(changed))
                    self.assertEqual(step["width"]["code"], "E_TYPE")
                    self.assertEqual(step["width"]["secondary"]["file"], core+".xdl")
                    if prev:
                        self.assertEqual(step["missing"]["code"], "E_MODULE")
                faults = entry["mutations"]
                self.assertEqual(faults["repair_rebuilt"], steps["pipe"]["rebuilt"])
                self.assertEqual(faults["irq_mutant_sha256"], fingerprint(mutate(files, "irq")[PIPE]))
                self.assertEqual(faults["irq_mutant_sha256"], local["mutated_sha256"])
                self.assertNotEqual(faults["irq_sv_sha256"], pipe["outputs"]["sv"])
                miss = faults["redirect"]
                self.assertEqual(b.rows[miss["branch"]-1][2]["next_pc"], 0x8000007c)
                self.assertEqual(b.rows[miss["fetch"]-1][2]["s0_araddr"], 0x80000074)
                self.assertEqual(b.rows[miss["sample"]-1][1]["retire"], 0)
                self.assertEqual((miss["signal"], miss["actual"]), ("retire", 1))
