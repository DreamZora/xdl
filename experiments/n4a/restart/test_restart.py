"""Offline coverage, source pinning and publication checks for ReConv."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...conv import audit, oracle
from ...stage7d.measure import digest
from . import EXAMPLE, GRAPH, LICENSE, _adapt, stage_sources
from .__main__ import FAULTS, clear_rows, stress

ARCHIVE = Path(__file__).with_name("results.json")


class Restart(unittest.TestCase):
    def test_project_is_reproducible_and_does_not_clobber(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            files = stage_sources(work)
            self.assertEqual(files[0].name, EXAMPLE.name)
            self.assertEqual({p.stem for p in files}, set(GRAPH))
            self.assertEqual(files, stage_sources(work))
            self.assertEqual((work/LICENSE.name).read_bytes(), LICENSE.read_bytes())
            self.assertEqual({p.name: digest(p) for p in files},
                             json.loads(ARCHIVE.read_text())["sources"])
            files[-1].write_text("// conflicting source\n")
            files[0].unlink()
            with self.assertRaisesRegex(ValueError, "refusing to replace"):
                stage_sources(work)
            self.assertFalse(files[0].exists())
            self.assertEqual(files[-1].read_text(), "// conflicting source\n")

    def test_every_register_and_write_enable(self):
        with TemporaryDirectory() as tmp:
            texts = {p.stem: p.read_text() for p in stage_sources(Path(tmp))}
        self.assertEqual(sum(t.count("        next ") for t in texts.values()), 43)
        self.assertEqual(sum(t.count("clear = clear,") for t in texts.values()), 27)
        self.assertEqual(texts["TileQueue"].count("!clear & w"), 8)
        self.assertIn("next load_col_oh = clear ? 1 :", texts["Array4"])
        for text in texts.values():
            for line in text.splitlines():
                if line.startswith("        next "):
                    self.assertIn(" = clear ? ", line)

    def test_unexpected_state_or_missing_update_fails(self):
        broken = ("    in rst: bit,\n    sync rising(clk) reset high(rst) {\n"
                  "        reg missing: bit = 0\n")
        with self.assertRaisesRegex(ValueError, "incomplete register"):
            _adapt("Pe", broken)
        with self.assertRaisesRegex(ValueError, "no unique initial"):
            _adapt("Pe", broken+"        next other = 1\n")
        with self.assertRaisesRegex(ValueError, "incomplete RAM"):
            _adapt("TileQueue", broken+"        next missing = 1\n")

    def test_independent_schedule_and_frozen_faults(self):
        report = json.loads(ARCHIVE.read_text())
        normal, sections = oracle.corpus()
        extra = stress(normal[-1]["after"])
        rows = clear_rows(normal+extra)
        self.assertEqual(audit.digest(rows), report["restarted_sha256"])
        self.assertEqual(audit.digest(normal+extra), report["baseline_sha256"])
        self.assertEqual(sum(r["inputs"]["rst"] for r in rows), 1)
        self.assertEqual([i for i, r in enumerate(rows, 1) if r["inputs"]["clear"]],
                         [21, 146, 2382, 4535, 6771, 6776, 6899, 9048, 9049])
        for n, field in ((6776, "launch"), (6899, "publish"), (9048, "last")):
            self.assertEqual(rows[n-1]["before"][field], 1)
            self.assertEqual(rows[n-1]["after"][field], 0)
        counts = [audit.transfers(case, normal[i:j], cancel) for case, i, j, cancel in sections]
        self.assertEqual(counts, report["runs"])
        for name, (_, _, _, n, pin, bad) in FAULTS.items():
            fault = report["faults"][name]
            self.assertEqual((fault["sample"], fault["pin"], fault["actual"]), (n, pin, bad))
        for result in report["hardware"]["outputs"].values():
            self.assertEqual(result["raw"]["clock_reset_clear_links"], 27)
            self.assertEqual(result["observations_per_run"], 2*len(rows)-1)
