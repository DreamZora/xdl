"""Rebuild the complete independent schedule and cross-check the checked-in reports."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage7d.measure import digest as file_hash
from .__main__ import sources
from .audit import digest, transfers
from .faults import FIRST, MUTATIONS
from .fault_matrix import RESULTS, TARGETS
from .oracle import corpus
from .project import stage_sources


def archive(file):
    return json.loads(RESULTS.with_name(file).read_text())


class FullRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = archive("results.json")

    def test_transactions(self):
        self.assertIs(self.report["quick"], False)
        rows, sections = corpus()
        observed = self.report["interpreter"]
        self.assertEqual(observed["sha256"], digest(rows))
        self.assertEqual(observed["events"]["checked"], len(rows)*2-1)
        self.assertEqual(observed["orc"], "E_TARGET")
        runs = [transfers(c, rows[i:j], cancel) for c, i, j, cancel in sections]
        self.assertEqual(runs, observed["runs"])
        self.assertEqual(sum(run["writes"] for run in runs), 525)
        self.assertEqual(sum(run["launches"] for run in runs if not run["cancelled"]), 378)

    def test_generated_sources_and_fault_sites(self):
        rows, _ = corpus(quick=True)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            stage_sources(work)
            self.assertEqual(self.report["sources"], sources(work))
            self.assertEqual(self.report["mutations"].keys(), MUTATIONS.keys())
            self.assertEqual(MUTATIONS.keys(), FIRST.keys())
            for name, (module, old, _) in MUTATIONS.items():
                fault = self.report["mutations"][name]
                n, tag, pin = FIRST[name]
                self.assertEqual(fault["file"], module + ".xdl")
                self.assertEqual(fault["phase"], "after")
                text = (work / fault["file"]).read_text().splitlines()
                self.assertIn(old, text[fault["line"]-1])
                self.assertEqual((fault["sample"], fault["tag"], fault["pin"]), (n, tag, pin))
                self.assertEqual(fault["expected"], rows[n-1]["after"][pin])
                self.assertNotEqual(fault["expected"], fault["actual"])

    def test_hardware_and_cost(self):
        probe = json.loads((RESULTS.parent / "hardware" / "probe.json").read_text())
        cost = archive("cost.json")
        self.assertEqual(cost["compiler_sha256"], self.report["binaries"]["compiler"])
        self.assertEqual(cost["sources"], self.report["sources"])
        self.assertEqual(cost["counts"]["clock_bindings"], 27)
        self.assertEqual(cost["counts"]["sta"], "not_run")
        self.assertEqual(set(self.report["hardware"]), set(TARGETS))
        for target, item in self.report["hardware"].items():
            self.assertEqual(item["samples"], self.report["interpreter"]["samples"])
            self.assertEqual(item["observations_per_replay"], 2*item["samples"]-1)
            raw = item["raw"]
            self.assertEqual((raw["definitions"], raw["children"], raw["pes"]), (12, 44, 16))
            self.assertEqual(raw["memory_bits"] + raw["flops"], 3128)
            self.assertEqual(raw["memory_bits"] + raw["data_flops"], 512)
            self.assertEqual(item["mapped"]["flops"], probe[target]["default"]["flops"])
            self.assertEqual(item["sha256"], probe[target]["sha256"])
            self.assertEqual(item["sha256"], cost["cold"][target]["sha256"])
        for stats in cost["cold"].values():
            for key in ("ns", "peak_kib"):
                self.assertEqual(len(stats[key]), 11)
                self.assertTrue(all(x > 0 for x in stats[key]))

    def test_hardware_fault_coverage(self):
        matrix = archive("faults.json")
        self.assertEqual(matrix["first_differences_sha256"], file_hash(RESULTS))
        self.assertEqual(matrix["replay_count"], 80)
        self.assertEqual(matrix["tools"]["compiler"], self.report["binaries"]["compiler"])
        self.assertEqual(set(matrix["outputs"]), {f"{n}/{t}" for n in FIRST for t in TARGETS})
        for key, checksum in matrix["outputs"].items():
            target = key.split("/")[1]
            self.assertEqual(len(bytes.fromhex(checksum)), 32)
            self.assertNotEqual(checksum, self.report["hardware"][target]["sha256"])
