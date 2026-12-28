"""Deliberately break one condition at a time on the archived independent oracles."""
from hashlib import sha256
import unittest

from . import INPUTS, check, expected, historical, width_change
from .archive import verify


class Contract(unittest.TestCase):
    def setUp(self):
        self.sha = "0"*64
        self.version = "xdl release-test"
        self.fixed = {name: dict(sha256="1"*64, rtl_bytes=row["rtl"]["sv"]["rtl_bytes"]+6)
                      for name, row in historical("irq")["projects"].items()}

    def oracle(self, suite):
        return expected(suite, self.sha, self.version, self.fixed)

    def reject(self, suite, raw, message):
        with self.assertRaisesRegex(ValueError, message):
            check(suite, raw, self.sha, self.version, self.fixed)

    def test_all_inputs(self):
        for name in INPUTS:
            check(name, self.oracle(name), self.sha, self.version, self.fixed)

    def test_hidden_failures(self):
        irq = self.oracle("irq")
        irq["projects"]["moved"]["narrow_claim"]["sample"] = 545
        self.reject("irq", irq, "narrow_claim.sample")
        bus = self.oracle("r5")
        bus["projects"]["irq"]["direct"]["versus_axi"]["equal"] = True
        self.reject("r5", bus, "versus_axi.equal")
        late = self.oracle("traps")
        late["faults"].pop("consume_old_error")
        self.reject("traps", late, "consume_old_error")
        dma = self.oracle("dma")
        dma["projects"]["pipe/retry"]["memory"]["commands"][0]["error"] = 0
        self.reject("dma", dma, "commands.*error")

    def test_stale_data_and_wrong_candidate(self):
        cache = self.oracle("cache")
        cache["records"]["stale-cpu/quiet"]["program"]["exit"] = 1
        self.reject("cache", cache, "program.exit")
        self.reject("cache", self.oracle("short"), "changed keys")
        other = self.oracle("short")
        other["tools"]["xdl_sha256"] = "9"*64
        self.reject("short", other, "xdl_sha256")

    def test_priority(self):
        blind = self.oracle("priority")
        blind["indistinguishable"]["old/race"]["dma_wins"] = 1
        self.reject("priority", blind, "dma_wins")
        ram = self.oracle("shared")
        ram["faults"]["cpu_priority"]["first_difference"][0] = 4
        self.reject("shared", ram, "first_difference")

    def test_hardware(self):
        hw = self.oracle("r7hw")
        hw["targets"]["gates"]["cost"]["mapped_ns"] += 1
        check("r7hw", hw, self.sha, self.version)
        hw["targets"]["gates"]["cost"]["export"]["sha256"] = "f"*64
        self.reject("r7hw", hw, "export.sha256")
        hw["targets"]["gates"]["cost"]["mapped_ns"] = 0
        self.reject("r7hw", hw, "missing cost")

    def test_mux_width_only(self):
        old = b"(interval ? period : count)\n"*2
        ref = dict(sha256=sha256(old).hexdigest(), rtl_bytes=len(old))
        new = b"16'(interval ? period : count)\n"*2
        self.assertEqual(width_change(new, ref)["rtl_bytes"], len(old)+6)
        with self.assertRaisesRegex(ValueError, "other SV"):
            width_change(new+b"\n", ref)
        with self.assertRaisesRegex(ValueError, "exactly two"):
            width_change(old, ref)

    def test_partial_run(self):
        for static, quick in ((False, False), (True, True)):
            with self.assertRaisesRegex(ValueError, "full static"):
                verify(dict(compiler_sha256=self.sha, static_verified=static, quick=quick), {}, self.sha)
