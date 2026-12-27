"""Rebuild source manifests and validate the archived reset matrix without EDA tools."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..r8 import firmware as fw
from ..r8.system import write_history
from . import fixture, hardware
from .__main__ import reference
from .fixture import CASES, HERE, IMAGES, INPUTS, PINS, Stimulus


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())

    def test_inputs_and_projects(self):
        for mode in IMAGES:
            with self.subTest(mode=mode), TemporaryDirectory() as d:
                folder = Path(d)
                fixture.project(folder, mode)
                self.assertEqual(sha256((folder/"project.json").read_bytes()).hexdigest(),
                                 self.report["projects"][mode])
        self.assertEqual(set(self.report["cases"]), {case.name for case in CASES})
        for case in CASES:
            with self.subTest(case=case.name):
                stimulus = Stimulus(case)
                data = "".join(hardware.bits(INPUTS, row)+"\n" for row in stimulus.events)
                info = self.report["cases"][case.name]
                self.assertEqual(info["inputs_sha256"], sha256(data.encode()).hexdigest())
                self.assertEqual(info["events"], len(stimulus.events))
                for start in stimulus.scans:
                    rows = stimulus.events[start:start+256]
                    self.assertEqual([r["scan_addr"] for r in rows], list(range(256)))
                    self.assertEqual(len({(r["sys_clk"], r["io_clk"]) for r in rows}), 1)
                pre = stimulus.pre[case.cut]
                post = stimulus.post[case.cut]
                self.assertEqual(post-pre, 1+int(case.early))
                self.assertEqual(stimulus.events[post]["rst_n"], int(not case.external))
                self.assertEqual(stimulus.events[post]["io_clk"], int(case.resume < case.cut))

    def test_retention_and_delivery(self):
        for case in CASES:
            with self.subTest(case=case.name):
                info = self.report["cases"][case.name]
                dma, uart = info["dma"], info["uart"]
                prefix = 36 if case.external else 40 if case.mode == "off" else 32
                self.assertEqual(dma["prefix_bytes"], prefix)
                self.assertEqual(dma["actual_bytes"], prefix+5)
                self.assertEqual(dma["raw_grant_bytes"], prefix+5+4*int(case.mode == "off"))
                self.assertEqual(dma["cut"], case.cut)
                self.assertEqual(dma["accepted_w"], [n-1 for n in dma["write_candidates"]])
                self.assertEqual(len(dma["completed_b"]), 1 if case.mode == "handoff" else 2)
                self.assertEqual(dma["cancelled"], "B" if case.mode == "handoff" else "write")
                ram = bytearray(fw.data())
                ram[0x200:0x200+prefix] = ram[0x40:0x40+prefix]
                before = sha256(ram).hexdigest()
                ram[0x340:0x345] = ram[0xc0:0xc5]
                self.assertEqual(dma["ram_sha256"], [before, before, sha256(ram).hexdigest()])
                self.assertEqual(uart["bytes_hex"], "ad" if case.external else "96015ae34b")
                self.assertEqual(uart["cancelled_hex"], "96015ae3" if case.external else "")
                self.assertEqual(uart["full"], uart["pushes"][3]+1)
                self.assertEqual(len(uart["pushes"]), 5)
                self.assertLess(uart["full"], case.resume)
                self.assertLess(uart["full"], case.cut)
                self.assertEqual(info["program"]["blocked_polls"], 4 if case.resume > case.cut else 0)
                if case.external:
                    self.assertEqual(sum(n > case.cut for n in uart["delivered"]), 1)
                else:
                    self.assertEqual(len(uart["delivered"]), 5)
                    self.assertEqual(uart["launches"], [case.resume+6+500*i for i in range(5)])

    def test_cancelled_write_is_not_reconstructed(self):
        pending = dict(wd_reset=0, wr_fire=1, wr_strb=15, wr_data=0xca8a4a0a,
                       grant_addr=0x80004228, grant_dma=1)
        for sample, resets in ((pending, {0}), (pending | dict(wd_reset=1), set())):
            self.assertEqual(write_history([sample], reset_edges=resets), (fw.data(), [0, 0]))
        ram, counts = write_history([pending])
        self.assertEqual((counts, ram[0x228:0x22c]), ([0, 4], bytes.fromhex("0a4a8aca")))

    def test_coverage_and_controls(self):
        expected = {f"{mode}/{target}" for mode in IMAGES for target in hardware.FILES}
        self.assertEqual(set(self.report["hardware"]), expected)
        self.assertEqual(set(self.report["exports"]), expected)
        for key, build in self.report["hardware"].items():
            cases = [c.name for c in CASES if key.startswith(c.mode+"/")]
            self.assertEqual(build["events"], {phase+"/"+c: self.report["cases"][c]["events"]
                                                for phase in ("raw", "mapped") for c in cases})
            packed = build["packed_assignment"]
            if key.startswith("off/"):
                for phase in ("raw", "mapped"):
                    self.assertEqual(packed[phase+"/external-first"], "matched")
                    value = packed[phase+"/external-frame"]
                    if phase == "raw" and key in ("off/sv", "off/v"):
                        self.assertEqual(value, "matched")
                    else:
                        self.assertIn("event 738 probe_ram", value)
                        self.assertIn(f"expected {0x3cc3a55a:032b} got {0xc9894909:032b}", value)
        self.assertIn("0x80004228", self.report["faults"]["store"])
        self.assertIn("edge 307 UART", self.report["faults"]["serial"])

    def test_hardware_mismatch_identifies_event_and_signal(self):
        good = dict.fromkeys(PINS, 0)
        bad = good | dict(probe_ram=1)
        trace = "\n".join(reference([good, bad])+["PASS"])
        with self.assertRaisesRegex(ValueError, "event 1 probe_ram"):
            hardware.compare(reference([good]*2), trace, "mutation")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            hardware.compare(reference([good]*2), trace[:-2], "truncated")
