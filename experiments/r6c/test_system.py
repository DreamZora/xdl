"""Reconstruct both core configurations and exercise failure boundaries without tools."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import firmware, generate, system
from .__main__ import ARCHIVE, OLD, pair, summarize


class System(unittest.TestCase):
    def test_archive_and_hardware(self):
        archive = json.loads(ARCHIVE.read_bytes())
        hardware = json.loads((ARCHIVE.parent/"hardware/results.json").read_bytes())["inputs"]
        self.assertEqual(archive["engine"], "interpreter")
        self.assertTrue(archive["rebuilt"])
        self.assertEqual((archive["outputs"], archive["bits"]), (147, 1489))
        projects = {}
        for core in generate.CORES:
            for profile in firmware.PROFILES:
                with TemporaryDirectory() as t:
                    work = Path(t)
                    case = system.prepare(work, core, profile)
                    name = f"{core}/{profile}"
                    expected = archive["projects"][name].copy()
                    self.assertIn("E_TARGET: LLVM ORC does not support memory cells",
                                  expected.pop("orc_rejection"))
                    actual = summarize(work, case, case.rows)
                    self.assertEqual(actual, expected)
                    self.assertEqual(actual["vectors_sha256"], hardware[name]["vectors_sha256"])
                    self.assertEqual(actual["cpu"], hardware[name]["cpu"])
                    self.assertEqual(actual["memory"]["memory_sha256"], hardware[name]["ram_sha256"])
                    projects[name] = actual
        self.assertEqual(projects.keys(), archive["projects"].keys())
        self.assertEqual(pair(projects), archive["pairs"])
        self.assertEqual(sum(x["samples"] for x in projects.values()), 20595)
        self.assertEqual(sum(x["scan"] for x in projects.values()), 1536)

    def test_collisions_are_rejected_before_top_generation(self):
        with self.assertRaisesRegex(ValueError, "rd_data"):
            generate.disjoint(generate.OBSERVED, generate.shared.DEBUG)
        self.assertIn("drive rd_data = cpu.rd_data", generate.top_source("pipe"))
        self.assertIn("drive mem_rd_data = shared.rd_data", generate.top_source("pipe"))

    def test_fault_identity(self):
        faults = json.loads(ARCHIVE.read_bytes())["mutations"]
        self.assertEqual(faults["irq"]["mutated_sha256"],
                         json.loads(OLD.read_bytes())["local"]["mutated_sha256"])
        for key, sample, signal, expected in (("irq", 379, "local_fetch", 1),
                                               ("shadowed_writeback", 4, "rd_data", 8192)):
            item = faults[key]
            self.assertEqual((item["sample"], item["signal"], item["expected"], item["actual"]),
                             (sample, signal, expected, 0))
            self.assertIn(f"sample {sample} phase=after signal={signal}", item["diagnostic"])

    def test_scan_reset_and_first_post_exit_offer(self):
        with TemporaryDirectory() as t:
            case = system.prepare(Path(t), "pipe", "race")
        first = case.samples
        for n, edge, key in ((first, 2, "local_addr"), (first, 1, "m0_arvalid"),
                             (first+1, 2, "d_wvalid"), (first+2, 0, "scan_addr"),
                             (first+7, 2, "probe_ram"), (-1, 1, "probe_rom")):
            rows = case.rows.copy()
            row = list(rows[n])
            row[edge] = row[edge] | {key: row[edge][key] ^ 1}
            rows[n] = tuple(row)
            with self.assertRaisesRegex(ValueError, "scan|reset offer"):
                system.audit(case, rows)
        with self.assertRaisesRegex(ValueError, "incomplete memory scan"):
            system.audit(case, case.rows[:-1])

    def test_full_scan_must_agree_with_writes(self):
        with TemporaryDirectory() as t:
            case = system.prepare(Path(t), "old", "retry")
        for key in ("probe_rom", "probe_ram"):
            rows = case.rows.copy()
            pins, post, pre = rows[case.samples]
            corrupt = {key: post[key] ^ 0xff}
            rows[case.samples] = pins, post | corrupt, pre | corrupt
            with self.assertRaisesRegex(ValueError, "image|scan"):
                system.audit(case, rows)

    def test_only_write_into_empty_directory(self):
        with TemporaryDirectory() as t:
            work = Path(t)
            sample = work/"DmaSoc.xdl"
            sample.write_text("preserve")
            with self.assertRaisesRegex(ValueError, "empty"):
                system.prepare(work, "pipe", "race")
            self.assertEqual(sample.read_text(), "preserve")
