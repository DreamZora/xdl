"""Check the recorded program, cold controls, failed edits, and independent pin traces."""
from copy import deepcopy
import unittest

from xumi_tools.project import digest
from . import ARCHIVE, FINAL, check_edits, check_joint, check_long, mappings, read, review


class Projects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = read(ARCHIVE)
        cls.compiler = cls.record["build"]["programs"]["B"]

    def test_archive(self):
        self.assertEqual(digest(ARCHIVE), "8fa8348918ea4eee2cb1dd5a2cae1c4c5e7717e45910b14c4c1064eab929ace4")
        result = review(self.record)
        self.assertEqual(result["joint"], dict(cross=96, hardware=24))
        self.assertEqual(result["edits"], dict(accepted=11, stale_lock=12, E_NAME=3, E_COMB_LOOP=1,
                                               E_IMPORT=1, E_TIMING_TARGET=2))
        self.assertEqual(result["dense"]["risks"], [])
        self.assertEqual(result["dense"]["budget_steps"], 27)
        session = result["session"]
        self.assertEqual(session["requests"], 2225)
        self.assertEqual(session["observations"], 59015)
        self.assertEqual(session["plan_hits"], 1010)
        self.assertEqual(session["outcomes"], dict(sources=102, simulation=1819,
                                                  E_NAME=102, E_MISMATCH=101, E_VECTOR=101))
        self.assertEqual(len(session["paired"]["risks"]), 20)
        self.assertEqual(session["isolated"]["risks"], [])
        self.assertEqual(session["isolated"]["dirty_kib"], [4388, 4764])

    def test_production(self):
        self.assertEqual(digest(FINAL), "2d07bfe53e59aba9bc12ac82ea307a8469409e2c3767a05263fc43aade5b80af")
        actual = read(FINAL)
        result = review(actual, production=True)
        self.assertEqual(result["dense"]["risks"], [])
        self.assertEqual(len(result["session"]["paired"]["risks"]), 22)
        self.assertEqual(result["session"]["isolated"]["risks"], [])
        self.assertEqual(actual["edits"], self.record["edits"])
        self.assertEqual(actual["joint"]["hardware"], self.record["joint"]["hardware"])
        for row, old in zip(actual["session"]["paired"], self.record["session"]["paired"], strict=True):
            self.assertEqual(row["hashes"], old["hashes"])

    def test_build_selection(self):
        with self.assertRaisesRegex(ValueError, "wrong build or tools"):
            review(self.record, production=True)
        with self.assertRaisesRegex(ValueError, "wrong build or tools"):
            review(read(FINAL))

    def test_wrong_binary_or_editor(self):
        for key in ("build", "tools"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "wrong build or tools"):
                review({**self.record, key: None})

    def test_changed_hot_or_cold_stream(self):
        for mode in ("hot", "cold"):
            data = deepcopy(self.record["edits"])
            data["revision"]["batch"][mode] = data["revision"]["edits"][mode]
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "batch or overlay"):
                check_edits(data)
        for name in ("rollback", "nested"):
            data = deepcopy(self.record["edits"])
            data[name].pop()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "streams"):
                check_edits(data)

    def test_failed_update_changes_lock(self):
        data = deepcopy(self.record["edits"])
        data["locks"]["restored"] = data["locks"]["stale"]["expected"]
        with self.assertRaisesRegex(ValueError, "changed lock"):
            check_edits(data)

    def test_wrong_editor_result(self):
        with self.assertRaisesRegex(ValueError, "PipeAdd"):
            check_edits(dict(self.record["edits"], editor=""))

    def test_cross_compiler_key_reused(self):
        data = deepcopy(self.record["joint"])
        rows = data["cases"]["modified"]["rows"]
        rows[1]["units"]["tx"]["key"] = rows[0]["units"]["tx"]["key"]
        with self.assertRaisesRegex(ValueError, "unit key mismatch"):
            check_joint(data, self.compiler)

    def test_disabled_service_uses_modified_trace(self):
        data = deepcopy(self.record["joint"])
        hw = data["hardware"]
        hw["disabled"]["outputs"]["sv"]["trace"] = hw["modified"]["outputs"]["sv"]["trace"]
        with self.assertRaisesRegex(ValueError, "hardware traces"):
            check_joint(data, self.compiler)

    def test_cold_reply_replaced_by_hot(self):
        data = deepcopy(self.record["session"])
        hashes = next(row["hashes"] for row in data["paired"] if row["step"] == "same")
        hashes[-1] = hashes[-2]
        with self.assertRaisesRegex(ValueError, "session inputs or replies"):
            check_long(data, self.compiler)

    def test_session_restarted(self):
        data = deepcopy(self.record["session"])
        data["isolated"]["samples"][-1]["memory"]["start"] += 1
        with self.assertRaisesRegex(ValueError, "restarted session"):
            check_long(data, self.compiler)


class Mappings(unittest.TestCase):
    def setUp(self):
        self.record = read(mappings.ARCHIVE)

    def test_return_to_baseline(self):
        result = mappings.review(self.record)
        self.assertEqual(result["after_same"], result["copy"])
        self.assertGreater(result["same"]["elf_shared"], result["alone"]["elf_shared"])

    def test_production(self):
        actual = read(mappings.FINAL)
        result = mappings.review(actual, production=True)
        self.assertEqual(actual["stream"], self.record["stream"])
        self.assertEqual(result["same"]["elf_shared"], 3808)
        with self.assertRaisesRegex(ValueError, "program or replies"):
            mappings.review(actual)

    def test_wrong_file(self):
        self.record["peers"]["copy"] = self.record["peers"]["same"]
        with self.assertRaisesRegex(ValueError, "inode control"):
            mappings.review(self.record)

    def test_anonymous_charge_changed(self):
        self.record["rows"]["same"]["groups"]["heap"]["Anonymous"] -= 4
        with self.assertRaisesRegex(ValueError, "drop not explained"):
            mappings.review(self.record)

    def test_unclassified_sample(self):
        old = read(mappings.ARCHIVE.with_name("unclassified.json.gz"))
        with self.assertRaisesRegex(ValueError, "incomplete mapping groups"):
            mappings.review(old)
        for label, row in old["rows"].items():
            current = self.record["rows"][label]
            for key in ("private", "pss", "rss", "dirty"):
                self.assertEqual(current["memory"][key], row["memory"][key])
