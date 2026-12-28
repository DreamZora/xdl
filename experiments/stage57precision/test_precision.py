"""Cross-check the timing adapter on pinned single-clock reports and real long periods."""
from decimal import Decimal
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.timing.common import check_times

PROJECT = Path("examples/stage10")
LIBS = os.getenv("XDL_LIBERTY")
XDL = Path(os.getenv("XDL_COMPILER", "target/release/xdl"))


class PathTime(unittest.TestCase):
    def test_evidence_must_agree_in_seconds_and_at_display_precision(self):
        # Slow corner, g32/Q to g40/D, setup at 100 ns. Displayed difference is off by 5 fs.
        text = "PATH_SECONDS 4.654255314484601e-10 9.97768196953075e-8 9.931139288710256e-8\n"
        fields = ("0.465426", "99.776825", "99.311394")
        check_times(text, fields, "max", "MET", "long")
        faults = [
            ("", fields, "max", "MET"),
            (text * 2, fields, "max", "MET"),
            (text.replace(text.split()[1], "nan"), fields, "max", "MET"),
            (text.replace(text.split()[3], "inf"), fields, "max", "MET"),
            (text.replace(text.split()[2], "0"), fields, "max", "MET"),
            (text, fields, "min", "MET"),
            (text, fields, "max", "VIOLATED"),
            # Forging both forms of the slack must still fail the independent subtraction.
            (text.replace(text.split()[3], "0"), (*fields[:2], "0.000000"), "max", "MET"),
        ]
        for i in range(3):
            false = list(fields)
            false[i] = str(Decimal(false[i]) + Decimal("0.000001"))
            faults.append((text, false, "max", "MET"))
        for case, args in enumerate(faults):
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, "E_SLACK"):
                check_times(*args, "altered")

    @unittest.skipUnless(LIBS and XDL.is_file() and shutil.which("sta") and shutil.which("yosys"),
                         "needs XDL, pinned SG13G2 views, Yosys and OpenSTA")
    def test_long_periods_all_corners(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            clock = root / "clock.xdlt"
            for period, count in ((20, 7), (30, 0), (40, 27), (50, 29), (100, 67)):
                with self.subTest(period=period):
                    out = root / str(period)
                    clock.write_text(f"timing for PipeAdd {{ clock clk = period({period}ns) }}\n")
                    subprocess.run([sys.executable, "-m", "xdl_tools", "timing", PROJECT / "PipeAdd.xdl",
                                    "--target", PROJECT / "xdl.toml", "--compiler", XDL,
                                    "--timing", clock, "--timing", PROJECT / "ports.xdlt",
                                    "--liberty", LIBS, "--out", out], check=True, stdout=subprocess.DEVNULL)
                    result = json.loads((out / "report.json").read_text())
                    self.assertEqual(result["status"], "met")
                    self.assertEqual(len(result["views"]), 3)
                    disagreements = 0
                    for name, corner in result["views"].items():
                        self.assertEqual((out / f"{name}.log").read_text().count("\nPATH_SECONDS "), 82)
                        rows = corner["checks"]
                        self.assertEqual(len({(r["start"], r["end"], r["mode"]) for r in rows}), 82)
                        for row in rows:
                            delta = row["required_fs"] - row["arrival_fs"]
                            display = Decimal(row["slack_ns"]) * 1_000_000
                            disagreements += abs(display - (delta if row["mode"] == "max" else -delta)) > 2
                    self.assertEqual(disagreements, count)
