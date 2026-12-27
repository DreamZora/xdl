"""Offline tests for the RAM scoreboards and original counterexamples."""
import json
from pathlib import Path
import tempfile
import unittest

from .analyze import inspect, lane0, pairs
from .system import HERE


def row(tick, re=0, ra=0, we=0, wa=0, wd=0, prior=0, captured=0, falling=0):
    return (tick, [re, ra, we, wa, wd, prior, captured, 0, 0], [0, 0, 0, 0, 0, 0, falling, captured, 0])


def sequence(second):
    return [row(2, we=1, wd=1), row(4, we=1, wa=1, wd=second),
            row(6, re=1, falling=1), row(8, re=1, ra=1, prior=1, captured=1, falling=second),
            row(10, prior=1, captured=second)]


class TestBoundaries(unittest.TestCase):
    def test_upper_bit_detected_even_when_lane_zero_matches(self):
        other = (1 << 271) | 1
        rows = sequence(other)
        self.assertIsNone(inspect(rows)["first"])
        rows[3][1][6] = rows[3][2][7] = other
        report = inspect(rows)
        self.assertEqual(report["first"]["capture"], 8)
        self.assertEqual(report["matched_current_read"], 1)
        self.assertEqual(report["falling_errors"], 0)
        self.assertEqual(lane0(1 << 33), -(1 << 33))

    def test_distinguish_falling_and_capture(self):
        rows = sequence(2)
        rows[2][2][6] = 2
        report = inspect(rows)
        self.assertEqual(report["falling_errors"], 1)
        self.assertEqual(report["capture_errors"], 0)
        rows[3][2][7] = 2
        with self.assertRaisesRegex(ValueError, "downstream capture"):
            inspect(rows)

    def test_no_filling_missing_evidence(self):
        with self.assertRaisesRegex(ValueError, "unwritten"):
            inspect([row(2, re=1)])
        with self.assertRaisesRegex(ValueError, "before capture"):
            inspect(sequence(2)[:-1])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.log"
            path.write_text("N26 P 2 1\n")
            with self.assertRaises(ValueError):
                list(pairs(path))

    def test_do_not_hide_collision(self):
        rows = sequence(2)
        rows[2][1][2] = 1
        self.assertEqual(inspect(rows)["collisions"], 1)


class TestRecord(unittest.TestCase):
    def test_core_and_migration(self):
        reference = json.loads((HERE.parent / "n5/results.json").read_text())["models"]
        record = json.loads((HERE / "analysis.json").read_text())
        runs = record["experiments"]
        self.assertEqual(runs["default"]["trace"], runs["explicit"]["trace"])
        for name, data in runs.items():
            bad = name in ("original", "default", "explicit")
            model = "obs" if bad else "fpga"
            self.assertEqual(data["core"], reference[model]["paired"])
            self.assertEqual(data["returncode"], int(bad))
            for key in ("output", "stages"):
                self.assertEqual(record["models"][model][key], reference[model][key])
            if name != "original":
                obs = data["observations"]
                self.assertEqual(obs["reads"], 58464)
                self.assertEqual(obs["falling_errors"], 0)
                self.assertEqual(obs["capture_errors"], 58328 if bad else 0)
                self.assertEqual(obs["matched_current_read"], obs["capture_errors"])
        migration = json.loads((HERE / "migration.json").read_text())
        for name, line in (("legacy", 21), ("imports", 22)):
            self.assertEqual(migration[name]["checked"], 367500)
            self.assertEqual(migration[name]["fault"], dict(sample=1, line=line, pin="total"))

    def test_relocation_uses_same_tool(self):
        moved = json.loads((HERE / "relocate.json").read_text())
        migration = json.loads((HERE / "migration.json").read_text())
        self.assertEqual(moved["compiler"], migration["imports"]["compiler"])
        self.assertEqual((moved["paths"], moved["sources"]), (17, 5))
        self.assertEqual(set(moved["hardware"]), {"sv", "v", "rtlil", "gates"})
        self.assertEqual(moved["old_map"], "E_STALE_MAP")

    def test_collision_and_historical_errors_stay_visible(self):
        from .verify import validate
        matrix = json.loads((HERE / "replay.json").read_text())
        validate(matrix)
        matrix["icarus-xdl"]["short"][3] = 78
        with self.assertRaisesRegex(ValueError, "icarus-xdl"):
            validate(matrix)
        matrix["icarus-xdl"]["short"][3] = 52
        matrix["notiming-bank"]["read_errors"] = 0
        with self.assertRaisesRegex(ValueError, "notiming-bank"):
            validate(matrix)
