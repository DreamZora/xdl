"""Check archived inputs, edit scope, and arbitration witnesses offline."""
import json
from pathlib import Path
import unittest

from ...r5.edits import fingerprint
from ...stage8b.system import IMAGES
from ..generate import CORES, graph
from . import ORDER, SHARED, expected, mutate, workload
from .session import diagnose, trace_hash


class TestSession(unittest.TestCase):
    def test_invalidation(self):
        design = graph("pipe")
        for path, modules in (("code.hex", {"BootRom"}), ("data.hex", {"SharedRam"}),
                              ("DmaPlan.xdl", {"DmaPlan", "DmaCopy"}),
                              ("AxiBridge.xdl", {"AxiBridge$CLEAR_WORD$1025"})):
            self.assertEqual(expected({path: "new"}, {path: "old"}, design), modules | {"DmaSoc"})
        self.assertEqual(expected({"vectors.jsonl": "new"}, {"vectors.jsonl": "old"}, design), set())

    def test_same_hardware_delivery(self):
        here = Path(__file__).parent
        edits = json.loads((here / "results.json").read_text())
        hardware = json.loads((here.parent / "hardware/results.json").read_text())
        for name, result in edits["projects"].items():
            inputs = hardware["inputs"][name]
            for key in ("samples", "collisions", "ram_sha256", "vectors_sha256"):
                self.assertEqual(result[key], inputs[key])
            for target in ("v", "sv"):
                self.assertEqual(result["outputs"][target], hardware["projects"][name][target]["sha256"])

    def test_inputs_and_recovery(self):
        archive = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertEqual(set(ORDER), set(archive["projects"]))
        self.assertEqual([s["project"] for s in archive["steps"]], list(ORDER))
        seen = set()
        previous = None
        for step in archive["steps"]:
            name = step["project"]
            core, profile = name.split("/")
            self.assertEqual(step["restored"], name in seen)
            if previous is None:
                self.assertEqual(step["rebuilt"], sorted(graph(core)))
            else:
                unit = "BootRom" if previous.split("/")[0] == core else CORES[core]
                self.assertEqual(step["rebuilt"], sorted(["DmaSoc", unit]))
                self.assertEqual(step["reused"], 12)
            previous = name
            if name in seen:
                continue
            seen.add(name)
            case, files, info = workload(name)
            result = archive["projects"][name]
            self.assertEqual({k: result[k] for k in info}, info)
            self.assertEqual(result["trace_sha256"], trace_hash(case.rows))
            self.assertEqual(result["images"], {k: fingerprint(files[p]) for k, p in IMAGES.items()})
            self.assertEqual(set(result["outputs"]), {"v", "sv", "ir", "map"})
            fault = archive["faults"][name]
            bad = mutate(files, fault["edit"])
            self.assertEqual(fault["mutated_sha256"], fingerprint(bad[SHARED]))
            self.assertEqual(fault["repair_rebuilt"], ["DmaSoc", "SharedRam"])
            self.assertEqual(fault["observed"], profile != "quiet")
            if profile == "quiet":
                self.assertNotEqual(fault["sv_sha256"], result["outputs"]["sv"])
            else:
                observed = case.rows[fault["sample"]-1][1]
                self.assertEqual(observed[fault["signal"]], fault["expected"])
                self.assertNotEqual(fault["expected"], fault["actual"])
                self.assertEqual(fault["signal"], "grant_dma" if profile == "race" else "d_bresp")
        for core in CORES:
            counts = archive["counts"][core]
            self.assertEqual(counts["children"], 13)
            self.assertEqual(counts["memory_bits"], 16384)
            self.assertEqual(counts["register_bits"], 2270 if core == "pipe" else 2301)
            self.assertEqual(archive["faults"][core+"/quiet"]["mutated_sha256"],
                             archive["faults"][core+"/race"]["mutated_sha256"])

    def test_diagnostic_paths(self):
        archive = json.loads(Path(__file__).with_name("results.json").read_text())
        case, files, _ = workload(ORDER[0])
        for key in ("width", "image"):
            info = archive["faults"][key]
            reply = dict(ok=False, diagnostic=info | {"event": None})
            self.assertEqual(diagnose(reply, case, mutate(files, key), key), info)
            for extra in (dict(ok=True), dict(artifacts={}), dict(trace=[])):
                with self.assertRaises(ValueError):
                    diagnose(reply | extra, case, mutate(files, key), key)
