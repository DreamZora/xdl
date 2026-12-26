"""Negative tests for the evidence checker, with separate prototype inputs."""
from copy import deepcopy
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from ..syntax.project import Project
from ..syntax.verify_rtl import ROOT
from . import tracking_opt as opt


@unittest.skipUnless(shutil.which("yosys"), "requires Yosys")
class OptimizationEvidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Check the checker even before the Rust CLI has been built. The
        # acceptance command always constructs its inputs with the Rust CLI.
        files = {p.name: p.read_text() for p in (ROOT/"examples/mapping").glob("*.xdl")}
        with TemporaryDirectory() as tmp:
            build = Project().build(files, "TraceTop")
            cls.word = opt.snapshots(Path(tmp), build.rtl(target="rtlil"))
            cls.bits = opt.snapshots(Path(tmp), build.rtl(target="gates"))
            files["TraceLane.xdl"] = files["TraceLane.xdl"].replace("count ^ data", "count | data")
            isolated = Project().build(files, "TraceTop")
            cls.dead = opt.snapshots(Path(tmp), isolated.rtl(target="gates"))

    def lanes(self, snapshots):
        return [deepcopy(m[opt.LANE]) for m in snapshots]

    def test_shared_propagation_is_not_deletion(self):
        shared = opt._gates(self.lanes(self.bits), False)
        deleted = opt._gates(self.lanes(self.dead), True)
        self.assertEqual(len(shared["shared_xor"]), 8)
        self.assertEqual(shared["deleted"], [])
        self.assertEqual(len(set(deleted["deleted"])), 8)
        with self.assertRaisesRegex(ValueError, "untracked"):
            opt._gates(self.lanes(self.bits), True)

    def test_lost_or_reversed_xor_alias_is_not_evidence(self):
        lanes = self.lanes(self.bits)
        lanes[0]["netnames"]["unused"]["bits"].reverse()
        with self.assertRaisesRegex(ValueError, "operands"):
            opt._gates(lanes, False)

    def test_load_on_one_bit_invalidates_deletion(self):
        _, merged, cleaned = self.lanes(self.dead)
        reg = next(c for c in merged["cells"].values() if c["type"] == "$_SDFF_PP0_")
        reg["connections"]["D"] = opt._bus(merged, "unused")[-1:]
        with self.assertRaisesRegex(ValueError, "unused drives D"):
            opt._dead_bits(merged, cleaned)

    def test_swapped_sum_bits_must_fail_even_if_names_survive(self):
        for target, snapshots in (("rtlil", self.word), ("gates", self.bits)):
            lanes = self.lanes(snapshots)
            lanes[-1]["ports"]["value"]["bits"].reverse()
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "untracked"):
                if target == "rtlil":
                    opt._word(lanes)
                else:
                    opt._gates(lanes, False)

    def test_reset_bound_to_clock(self):
        lanes = self.lanes(self.bits)
        reg = next(c for c in lanes[1]["cells"].values() if c["type"] == "$_SDFF_PP0_")
        reg["connections"]["R"] = reg["connections"]["C"]
        with self.assertRaisesRegex(ValueError, r"count\[\d\] state"):
            opt._gates(lanes, False)

    def test_lost_optimized_snapshot(self):
        with self.assertRaisesRegex(ValueError, "missing stage"):
            opt.observe(self.bits[:2], "gates", {})
