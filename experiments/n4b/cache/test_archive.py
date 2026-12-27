"""Rebuild every project with the standard library and check the archived evidence."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage7d.measure import digest
from ..firmware import PROFILES
from . import prepare, program
from .__main__ import CASES
from .audit import expected, transfers


class TestArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = json.loads(Path(__file__).with_name("results.json").read_bytes())["cases"]

    def test_sources_and_images(self):
        self.assertEqual(set(self.cases), {f"{m}/{p}" for m, p in CASES})
        for name, case in self.cases.items():
            mode, profile = name.split("/")
            self.assertEqual(case["rom_sha256"], sha256(program(profile)).hexdigest())
            self.assertEqual(case["memory_sha256"], sha256(expected(mode)).hexdigest())
            self.assertEqual(case["scan"], 1024)
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                prepare(work, mode, profile)
                self.assertEqual(case["project_sha256"], digest(work/"project.json"))

    def test_pairs(self):
        for profile in PROFILES:
            bypass = self.cases["buffers/"+profile]
            managed = self.cases["handoff/"+profile]
            self.assertEqual(managed["samples"]-bypass["samples"], 168)
            self.assertEqual(managed["cache"]["clean_words"], 8)
            for key in ("uart", "control"):
                self.assertEqual(managed["cache"][key], bypass["cache"][key])
            for case, beats in ((bypass, 1), (managed, 4)):
                self.assertIsNone(case["first_stale"])
                self.assertEqual((case["exit"], case["uart"]), (1, [49, 50]))
                self.assertEqual(case["dma_grants"], 688 if profile.endswith("_retry") else 602)
                self.assertGreater(case["contested"], 0)
                self.assertEqual([h["job"] for h in case["handoffs"]], [0, 1])
                for h in case["handoffs"]:
                    self.assertEqual((len(h["input_stores"]), h["lower_reads"]), (beats, beats))
                    self.assertTrue(max(h["input_stores"]) < h["start"] < h["dma_first"] < h["ack"] < h["cpu_first"])

    def test_counterexamples(self):
        faults = (("dma", 236, 0x80004040, 0x83637f80, 0x7c9c807f),
                  ("cpu", 3348, 0x80004200, 0xffff77bf, 0x0dd7a26d))
        for owner, n, addr, want, got in faults:
            case = self.cases[f"stale-{owner}/poll"]
            self.assertEqual(case["first_stale"], dict(sample=n, owner=owner, address=addr,
                                                       expected=want, actual=got))
            self.assertEqual((case["exit"], case["uart"]), (5, []))
        self.assertEqual(self.cases["stale-dma/poll"]["handoffs"][0]["input_stores"], [])
        self.assertEqual(self.cases["stale-cpu/poll"]["handoffs"][0]["lower_reads"], 0)

    def test_unowned_transfer(self):
        pins = dict(local_req_valid=0, local_rsp_valid=0, lower_req_valid=1,
                    lower_req_ready=1, lower_fetch=0, lower_write_en=0, lower_addr=0x2000)
        with self.assertRaisesRegex(ValueError, "sample 2: unowned downstream"):
            list(transfers([({}, {}, None), ({}, {}, pins)]))
