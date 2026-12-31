"""Verify pin identities separately from direction and payload type."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...baselines import fixed, rle, runner
from ...mcu import generate, replay, wiring
from .trial import HISTORY, ROOT, expand, lower, route, streams

SAMPLES = json.loads(Path(__file__).with_name("samples.json").read_text())

COMPILER = ROOT / "target/release/xumi"


class Projects(unittest.TestCase):
    def test_all_generated_sources(self):
        for profile, count in zip(("basic", "full", "moved", "scale", "scale_plus"),
                                  (340, 406, 406, 1546, 1561), strict=True):
            with self.subTest(profile=profile), TemporaryDirectory() as tmp:
                work = Path(tmp)
                generate.materialize(work, profile)
                measured = SAMPLES[profile]
                self.assertEqual(lower(work, profile), (count, measured["sha256"]))
                self.assertEqual(len(expand(work, profile)), measured["bytes_expanded"])
                self.assertEqual(count, measured["lines"])

    def test_summary(self):
        for name in (*generate.PROFILES, "FixedPipe", "Rle"):
            rows = SAMPLES[name]
            ns = sorted(rows["ns"])
            self.assertEqual(len(ns), 101)
            self.assertGreater(ns[0], 0)
            self.assertEqual((rows["p50"], rows["p95"]), (ns[50], ns[95]))

    def test_bidirectional_projection(self):
        for spec, count in ((fixed, 1767), (rle, 2825)):
            wires = streams(spec)
            self.assertEqual(sum(map(len, wires)), SAMPLES[Path(spec.SOURCES[0]).stem]["fields"])
            self.assertTrue(all(k == v for group in wires for k, v in group.items()))
            self.assertEqual(len(route(spec).vectors), count)

    @unittest.skipUnless(COMPILER.is_file(), "requires release compiler")
    def test_mcu_compiling_faults(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            generate.materialize(work, "scale")
            lower(work, "scale")
            cmd = [COMPILER, *replay.command(work, "Mcu")]
            result = wiring.faults(work, "scale", cmd)
            self.assertTrue(result["restored"])
            self.assertEqual(result["stale_maps"], 6)
            errors = result["diagnostics"]
            self.assertEqual(len(errors), 10)
            self.assertRegex(errors["group"], "Mcu.extra0.psel.*select_extra0.*select_extra1")
            self.assertRegex(errors["mask"], "Mcu.local_addr.*15.*31")
            self.assertIn("soc.s2_araddr", errors["address"])

    @unittest.skipUnless(COMPILER.is_file(), "requires release compiler")
    def test_replay_and_equal_width_swap(self):
        for spec, pins, mismatch in (
            (fixed, ("seq_in", "addend"), (4, "after", "seq_out", 1, 63)),
            (rle, ("data_out", "length_out"), (2, "after", "data_out", 1, 128)),
        ):
            with self.subTest(pins=pins), TemporaryDirectory() as tmp:
                work = Path(tmp)
                cmd = runner.project(work, COMPILER, spec, source_root=HISTORY)
                case = route(spec)
                path = work / "vectors.jsonl"
                path.write_text(runner.vectors_text(case))
                runner.simulation(work, cmd, "interpreter", case.vectors)
                crossed = route(spec, pins)
                path.write_text(runner.vectors_text(crossed))
                proc = runner.invoke(work, cmd, "--sim", path.name, "--engine", "interpreter")
                runner.check_fault(proc, cmd, crossed, mismatch)
