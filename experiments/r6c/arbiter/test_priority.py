"""Keep the full-system blind spot tied to the standalone counterexample."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage7d.measure import digest
from .. import firmware, generate
from .probe import SOURCE, mutate


class Evidence(unittest.TestCase):
    def test_same_mutation(self):
        here = Path(__file__).resolve().parent
        report = json.loads((here/"priority.json").read_text())
        standalone = json.loads((here.parent/"shared/results.json").read_text())
        self.assertEqual(report["source"], digest(SOURCE))
        self.assertEqual(report["source"], standalone["source_sha256"])
        self.assertEqual(report["standalone"]["first"],
                         standalone["faults"]["cpu_priority"]["first_difference"])
        with TemporaryDirectory() as folder:
            work = Path(folder)
            (work/SOURCE.name).write_bytes(SOURCE.read_bytes())
            self.assertEqual(report["standalone"]["mutant"], mutate(work))
        runs = report["indistinguishable"]
        self.assertEqual(set(runs), {f"{c}/{p}" for c in generate.CORES for p in firmware.PROFILES})
        for name, run in runs.items():
            self.assertEqual(run["execution"] + firmware.SIZE//4, run["checked"])
            self.assertEqual(run["dma_wins"], 0)
            self.assertEqual(run["cpu_wins"], {"old/race": 7, "pipe/race": 4}.get(name, 0))
        self.assertEqual(sum(r["checked"] for r in runs.values()), 22131)
