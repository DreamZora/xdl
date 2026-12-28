"""Verify the frozen paths and decoded traces without the FPGA toolchain."""
from collections import Counter
from decimal import Decimal
import gzip
from hashlib import sha256
import json
import unittest

from ..stage82capture.check import BASE, SEAL
from . import FAST, HERE, MODES, PCF, PERIODS, SEEDS, digest

EVIDENCE = HERE/"evidence"
REPORT = json.loads((HERE/"results.json").read_text())


class Archive(unittest.TestCase):
    def test_identity(self):
        self.assertEqual(REPORT["seal"], digest(BASE/"seal.json"))
        self.assertEqual(REPORT["seal"], SEAL)
        self.assertEqual(REPORT["compiler"], "45262762076ed7edf83254c3781709d6ac3c068b7d2bd9ece5a2adf9944c607c")
        self.assertEqual(set(REPORT["layouts"]), set(MODES))
        self.assertEqual(len(list(EVIDENCE.glob("*.gz"))), 14)
        for mode, layouts in REPORT["layouts"].items():
            self.assertEqual(set(layouts), {"fast", *(f"seed{s}" for s in SEEDS)})
            self.assertEqual(len({entry["files"]["design.asc"] for entry in layouts.values()}), 3)
            self.assertEqual(layouts["seed41"]["files"]["design.asc"], layouts["fast"]["files"]["design.asc"])
            self.assertNotEqual(layouts["seed41"]["files"]["design.sdc"], layouts["fast"]["files"]["design.sdc"])
            for label, entry in layouts.items():
                self.assertEqual(entry["files"]["design.pcf"], digest(PCF))
                self.assertEqual(entry["resources"], dict(ICESTORM_LC=174 if mode=="initial" else 178,
                                                          SB_IO=48, SB_GB=5))
                self.assertEqual("readback" in entry, label != "fast")

    def test_readback(self):
        seal = json.loads((BASE/"seal.json").read_text())
        for mode in MODES:
            for seed in SEEDS:
                data = gzip.decompress((EVIDENCE/f"{mode}-seed{seed}-chip.bin.gz").read_bytes())
                self.assertEqual(len(data), 32220)
                run = REPORT["layouts"][mode][f"seed{seed}"]["readback"]
                self.assertEqual(run["files"]["chip.bin"], sha256(data).hexdigest())
                self.assertEqual(run["sites"]["FF"], 103)
                self.assertEqual(run["events"], seal["events"])
                self.assertEqual(run["fault"], dict(event=126, port="level", expected=97, observed=98))
                for case in ("normal", "restored"):
                    self.assertEqual(run["files"][case+".txt"], seal["files"][mode+".txt"])
                self.assertNotEqual(run["files"]["swapped.txt"], seal["files"][mode+".txt"])

    def test_path_totals(self):
        for mode, layouts in REPORT["layouts"].items():
            for label, row in layouts.items():
                with self.subTest(mode=mode, layout=label):
                    fast = label == "fast"
                    periods = FAST if fast else PERIODS
                    data = gzip.decompress((EVIDENCE/f"{mode}-{label}-paths.json.gz").read_bytes())
                    summary = row["timing"].copy()
                    self.assertEqual(sha256(data).hexdigest(), summary.pop("paths_sha256"))
                    result = json.loads(data)
                    self.assertEqual(result["summary"], summary)
                    self.assertEqual(len(result["clocks"]), 103)
                    self.assertEqual(summary["by_kind"], Counter(p["class"] for p in result["paths"]))
                    self.assertEqual(summary["by_kind"]["internal"], 1118 if mode=="initial" else 1143)
                    self.assertEqual(summary["by_kind"]["async_sr"], 51)
                    self.assertEqual(summary["rejected"], ["wire", "carry", "clock_to_q", "setup", "edge"])
                    self.assertEqual(summary["matched"]["critical"], 8)
                    for k in ("hold", "skew", "recovery_removal", "pad_delay", "cdc"):
                        self.assertEqual(summary[k], "unverified")
                    self.assertEqual(summary["falling_cell_table"], "missing")
                    self.assertEqual(summary["components"]["release_negative"], 18 if fast else 0)
                    self.verify_paths(result, periods, fast)

    def verify_paths(self, result, periods, fast):
        release = []
        for p in result["paths"]:
            arrival = sum(ps for _, ps in p["steps"]) + p["sdf_cq_ps"] + p["sdf_check_ps"]
            self.assertEqual(arrival, p["setup_ps"])
            if "recovery_delay_ps" in p:
                self.assertEqual((p["class"], p["launch"], p["capture"]),
                                 ("async_sr", "sample_clk", "sample_clk"))
                delay = Decimal("540.036") + sum(ps for _, ps in p["steps"]) + Decimal("159.696")
                self.assertEqual(Decimal(p["recovery_delay_ps"]), delay)
                release.append(periods["sample_clk"]*1000-delay)
            if p["class"] != "internal":
                self.assertIsNone(p["slack_ps"])
                self.assertIsNone(p["cell_table_slack_ps"])
                continue
            self.assertEqual(p["launch"], p["capture"])
            period = periods[p["launch"]]*1000
            self.assertEqual(p["slack_ps"], period - arrival)
            self.assertEqual(p["slack_ps"] < 0, fast)
            if p["launch"] == "sample_clk":
                check = result["lc_checks_max_corner_ps"]["SETUP"][p["end"].rsplit("/", 1)[1]]
                estimate = (Decimal("540.036") + max(map(Decimal, check.values()))
                            + sum(Decimal(ps) for _, ps in p["cell_table_steps"]))
                self.assertEqual(Decimal(p["cell_table_slack_ps"]), period-estimate)
            else:
                self.assertIsNone(p["cell_table_slack_ps"])
        self.assertEqual(len(release), 18)
        self.assertEqual(str(min(release)), result["summary"]["components"]["release_margin_min_ps"])
