"""Offline checks of the timing inventory and evidence, independent of EDA availability."""
from copy import deepcopy
import csv
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..project_manifest.targets import resolve
from ..stage7d.measure import digest
from . import CHECKS, FORMATS, PAIRS, PROJECT
from .analyze import FAULTS, summarize, validate_scenes
from .build import libraries
from .constraints import emit, ns

ARCHIVE = Path(__file__).with_name("evidence")


class Contract(unittest.TestCase):
    def test_arithmetic_support(self):
        self.assertEqual(len(set(CHECKS)), 82)
        self.assertEqual(len(PAIRS), 41)
        self.assertNotIn(("left[3]", "total[2]"), PAIRS)
        self.assertIn(("right[3]", "total[4]"), PAIRS)
        self.assertIn(("total[4]", "sum[4]"), PAIRS)

    def test_constraints(self):
        self.assertEqual(ns("-1/20"), "-0.05")
        with self.assertRaisesRegex(ValueError, "precision"):
            ns("1/3")
        timing = dict(format="xumi-timing-v1", scenario="default", unconstrained_io=[],
                      unconstrained_clocks=[], exceptions=[], clock_bindings=[],
                      clocks=[dict(port="clk", bit=0, rise_ns="0", fall_ns="5", period_ns="10")],
                      io_budgets=[dict(port="lhs", edge="falling")])
        for dialect in ("sdc", "xdc"):
            with self.assertRaisesRegex(ValueError, "lhs: unsupported falling"):
                emit(timing, dialect, ["rising"])
            with self.assertRaisesRegex(ValueError, "missing I/O"):
                emit(dict(timing, io_budgets=[]), dialect, ["rising"])
            with self.assertRaisesRegex(ValueError, "fully constrained"):
                emit(dict(timing, exceptions=["cut"]), dialect, ["rising"])

    def test_library(self):
        device = resolve(PROJECT).device.config
        with TemporaryDirectory() as tmp:
            (Path(tmp)/f"sg13g2_stdcell_{device['corners'][0]}.lib").write_text("wrong corner")
            with self.assertRaisesRegex(ValueError, "wrong Liberty"):
                libraries(Path(tmp), device)
            with self.assertRaisesRegex(ValueError, "ns and pF"):
                libraries(Path(tmp), dict(device, time_unit="ps"))

    def test_incomplete_and_negative_are_both_visible(self):
        slacks = dict.fromkeys(CHECKS, "1.1")
        del slacks[CHECKS[0]]
        slacks[CHECKS[-1]] = "-0.1"
        row = summarize(slacks, dict.fromkeys(CHECKS, 1))
        self.assertEqual(row["status"], "incomplete")
        self.assertEqual(row["max"]["violating_pairs"], 1)
        self.assertEqual(row["missing"], [CHECKS[0]])

    def test_archive(self):
        report = json.loads((ARCHIVE/"report.json").read_bytes())
        self.assertEqual(report["inputs"]["target"], resolve(PROJECT).lock())
        for name, value in report["inputs"]["sha256"].items():
            self.assertEqual(value, digest(PROJECT.parent/name))
        for fmt in FORMATS:
            folder = ARCHIVE/fmt
            mapping = json.loads((folder/"mapping.json").read_bytes())
            self.assertEqual(mapping["netlist"], digest(folder/"mapped.v"))
            with (folder/"slack_ns.tsv").open() as stream:
                rows = list(csv.DictReader(stream, delimiter="\t"))
            self.assertEqual([(r["launch"], r["capture"], r["mode"]) for r in rows], list(CHECKS))
            violation, = json.loads((folder/"violations.json").read_bytes())
            self.assertEqual(violation["clock"][0]["file"], "p1.xumt")
            for corner in report["liberty"]:
                values = {}
                for name in ("base", "tight", *FAULTS):
                    key = corner + "-" + name
                    values[name] = {k: row[key] for k, row in zip(CHECKS, rows) if row[key] != "missing"}
                    observed = report[fmt]["scenes"][key]
                    measured = summarize(values[name], dict.fromkeys(CHECKS, 1))
                    self.assertEqual(measured["observed"], observed["observed"])
                    self.assertEqual(measured["status"], observed["status"])
                    for mode in ("min", "max"):
                        self.assertEqual(measured[mode]["slack_ns"], observed[mode]["slack_ns"])
                bad = validate_scenes(values)
                if corner.startswith("slow"):
                    self.assertEqual(len(bad), 16)
                    for pin, name in zip(violation["worst"], ("launch", "capture")):
                        self.assertEqual(mapping["aliases"][pin], violation[name])
                    self.assertEqual(Decimal(violation["slack_ns"]), min(map(Decimal, values["tight"].values())))
                else:
                    self.assertFalse(bad)
                broken = deepcopy(values)
                broken["base"].pop(CHECKS[0])
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    validate_scenes(broken)
