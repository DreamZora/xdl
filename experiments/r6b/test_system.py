"""Negative controls and offline reconstruction for both sides of the core swap."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .. import r5
from ..r5 import paired
from ..stage7d.measure import digest
from .__main__ import ARCHIVE, BUSES, PROFILES, relation, run
from .system import audit, prepare, project


class Archived(unittest.TestCase):
    def test_six_pairs(self):
        saved = json.loads(ARCHIVE.read_bytes())
        self.assertEqual(saved["engine"], "interpreter")
        self.assertTrue(saved["rebuilt"])
        self.assertEqual(saved["r5_sha256"], digest(paired.RESULTS))
        self.assertEqual(set(saved["projects"]), set(PROFILES))
        for profile in PROFILES:
            expected = saved["projects"][profile]
            self.assertEqual(set(expected), set(BUSES))
            for bus, result in run(profile).items():
                record = expected[bus].copy()
                self.assertIn("E_TARGET: LLVM ORC does not support memory cells", record.pop("orc_rejection"))
                bindings = record.pop("bindings")
                self.assertEqual(bindings["memory_bits"], 16384)
                self.assertEqual(bindings["sta"], "not_run")
                self.assertEqual(bindings["children"], 31 if bus == "axi" else 28)
                self.assertEqual(bindings["clock_bindings"], 27 if bus == "axi" else 24)
                self.assertEqual(bindings["images"].keys(), {"CODE", "DATA"})
                self.assertEqual(json.loads(json.dumps(result)), record)


class Corruption(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            cls.case = prepare(Path(tmp), "axi", "poll")
        cls.body = cls.case.rows[:cls.case.samples]
        cls.done = r5.axi(cls.body)
        cls.trace, cls.checks = audit(cls.case, cls.case.rows)

    def test_wrong_path_response_still_matters(self):
        event = self.checks["discarded"][0]
        n = event["response"]
        op, addr, mask, value, resp = self.done[n]
        self.assertEqual((op, addr), ("F", 0x80000074))
        for replacement in [(op, addr, mask, value ^ 1, resp), (op, addr, mask, value, 2),
                            ("R", addr, mask, value, resp), (op, addr+4, mask, value, resp), None]:
            changed = self.done.copy()
            if replacement:
                changed[n] = replacement
            else:
                del changed[n]
            with self.assertRaises(ValueError):
                project(self.body, changed, self.trace.rom, True)

    def test_wrong_target_and_register(self):
        n = self.checks["discarded"][0]["issue"]
        for sample, field, mask in [(n, "next_pc", 4), (8, "rd_data", 1), (n+1, "rd_we", 1)]:
            rows = self.case.rows.copy()
            pins, post, pre = rows[sample-1]
            rows[sample-1] = pins, post, pre | {field: pre[field] ^ mask}
            with self.assertRaises(ValueError):
                audit(self.case, rows)

    def test_reset_scan_is_not_a_digest_only(self):
        for pin in ("probe_ram", "probe_rom", "s1_awvalid", "m0_arvalid", "retire"):
            rows = self.case.rows.copy()
            pins, post, pre = rows[-1]
            rows[-1] = pins, post, pre | {pin: pre[pin] ^ 1}
            with self.assertRaisesRegex(ValueError, f"scan word 255 {pin}"):
                audit(self.case, rows)
        with self.assertRaisesRegex(ValueError, "memory scan"):
            audit(self.case, self.case.rows[:-1])

    def test_mutating_retry_or_suffix(self):
        with TemporaryDirectory() as tmp:
            fast = prepare(Path(tmp), "fast", "poll")
        direct, _ = audit(fast, fast.rows)
        old = json.loads(paired.RESULTS.read_bytes())["projects"]["poll"]["direct"]
        options = dict(direct=True, physical=False, retry_body=old["versus_axi"]["extra"])
        self.assertEqual(relation(self.trace, direct, **options)["first"], 78)
        for i in (0, *range(77, 88), -1):
            events = list(direct.events)
            events[i] = replace(events[i], payload=(0, 0, 0, 0))
            with self.assertRaises(ValueError):
                relation(self.trace, replace(direct, events=tuple(events)), **options)
        with self.assertRaises(ValueError):
            relation(self.trace, self.trace, **options)
        with self.assertRaises(ValueError):
            relation(self.trace, replace(direct, tx=()), **options)
