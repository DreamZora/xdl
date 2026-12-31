"""Structural contracts without a PDK and end-to-end checks with pinned models."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from experiments.constraints.modes import FAST, HERE as MODES, SLOW, TYP
from experiments.constraints.modes.analysis import load
from experiments.constraints.modes.measure import fs
from experiments.stage10 import PROJECT
from xumi_tools.timing import mapping, opensta, settings
from xumi_tools.timing.constraints import lower
from xumi_tools.project import resolve

HERE = Path(__file__).resolve().parent
ADD = PROJECT.parent
XUMI = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()
LIBERTY = os.getenv("XUMI_LIBERTY")


def source(clock="p10.xumt", ports=ADD/"ports.xumt"):
    return [ADD/"PipeAdd.xum", "--target", PROJECT, "--timing", ADD/clock, "--timing", ports]


def logical(report, name):
    if "/" not in name:
        return name
    row, = report["resources"]["aliases"][name.split("/")[0]]
    return row["signal"].removeprefix(report["top"]+".")


def ram_pairs():
    # A word can be rewritten, held or read. Mask and data are bit-local.
    for i in range(2):
        q = f"result[{i}]"
        yield q, f"q[{i}]"
        for signal in ("raddr", "re", q):
            yield signal, q
        for address in range(2):
            cell = f"cells[{address}][{i}]"
            yield cell, q
            for signal in ("waddr", "we", f"mask[{i}]", f"wdata[{i}]", cell):
                yield signal, cell


class Contracts(unittest.TestCase):
    def test_fanout_and_missing(self):
        self.assertEqual(mapping.pairs({2: "in", 4: "r/Q"}, {"r/D": 5, "out": 4}, {5: [2, 4]}),
                         [("in", "r/D"), ("r/Q", "out"), ("r/Q", "r/D")])
        for bit in ("1", 4, 6):
            with self.assertRaisesRegex(ValueError, "E_PATH"):
                mapping.pairs({2: "unused", 4: "r/Q"}, {"out": bit}, {})

    def test_register_contract(self):
        lock = resolve(PROJECT).target
        primitive = lock["packages"][lock["selected"]["primitive"]]["config"]
        primitive["inactive"]["RESET_B"] = "0"
        with self.assertRaisesRegex(ValueError, "E_PIN"):
            settings(lock)


class _Cli:
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)

    def invoke(self, *args, result=0, diagnostic=None):
        proc = subprocess.run([sys.executable, "-m", "xumi_tools.timing", *args, "--compiler", XUMI],
                              text=True, capture_output=True, timeout=120)
        self.assertEqual(proc.returncode, result, proc.stderr or proc.stdout)
        row = json.loads(proc.stderr if result == 2 else proc.stdout)
        if diagnostic:
            self.assertEqual(row["code"], diagnostic, row)
        return row


class Integration(_Cli, unittest.TestCase):
    def test_export_only(self):
        folder = self.work/"sdc"
        row = self.invoke(PROJECT, "--export-only", "--out", folder)
        self.assertEqual((row["status"], row["views"]), ("not_run", {}))
        emitted = (folder/"design.sdc").read_text()
        self.assertEqual(emitted.count("_delay "), 26)
        self.invoke(PROJECT, "--check-sdc", folder/"design.sdc", "--export-only", "--out", self.work/"ok")
        bad = self.work/"edited.sdc"
        bad.write_text(emitted+"set_false_path -from [all_inputs]\n")
        self.invoke(PROJECT, "--check-sdc", bad, "--export-only", "--out", self.work/"error",
                    result=2, diagnostic="E_SDC")
        self.assertFalse((self.work/"error").exists())

    def test_uncovered_inputs(self):
        error = ["--export-only", "--out", self.work/"error"]
        self.invoke(ADD/"PipeAdd.xum", "--target", PROJECT, *error, result=2, diagnostic="E_CLOCK")
        self.invoke(*source()[:-2], *error, result=2, diagnostic="E_BUDGET")
        wrong = self.work/"ports.xumt"
        wrong.write_text((ADD/"ports.xumt").read_text().replace("rising", "falling"))
        self.invoke(*source(ports=wrong), *error, result=2, diagnostic="E_BUDGET")
        clock = self.work/"clock.xumt"
        clock.write_text("timing for Counter { clock clk = 10ns }\n")
        self.invoke(ADD.parent/"counter/next.xum", "--target", PROJECT, "--timing", clock,
                    *error, result=2, diagnostic="E_UNSUPPORTED")
        self.assertFalse((self.work/"error").exists())


@unittest.skipUnless(LIBERTY, "set XUMI_LIBERTY for Yosys, OpenSTA and mapped simulation")
class Hardware(_Cli, unittest.TestCase):
    def build(self, name, *args, result=0):
        dest = self.work/name
        self.invoke(*args, "--liberty", LIBERTY, "--out", dest, result=result)
        report = json.loads((dest/"report.json").read_bytes())
        self.assertEqual(report["status"], "violated" if result else "met")
        self.assertEqual(report["vivado"], "not_run")
        return report

    def test_three_scenarios(self):
        expected = load(MODES/"evidence/rtlil")
        actual = {}
        for mode, args in (("control", [PROJECT]), ("speed", source("p1.xumt")),
                           ("peripheral", source(ports=MODES/"peripheral.xumt"))):
            report = self.build(mode, *args, result=int(mode != "control"))
            for corner, view in report["views"].items():
                self.assertEqual((view["expected"], view["observed"]), (82, 82))
                for row in view["checks"]:
                    key = mode, corner, logical(report, row["start"]), logical(report, row["end"]), row["mode"]
                    self.assertNotIn(key, actual)
                    actual[key] = (row["arrival_fs"], row["required_fs"], fs(row["slack_ns"]), corner)
        self.assertEqual(len(actual), 738)
        self.assertEqual(actual, expected)

    def test_ram(self):
        report = self.build("ram", HERE/"xumi.toml")
        self.assertEqual(report["resources"]["registers"], 6)
        memory = report["resources"]["memories"]["Ram.cells"]
        self.assertEqual([memory[k] for k in ("read", "latency", "masked", "read_ports", "write_ports",
                                               "distinct_word_registers")], ["read_old", 1, True, 1, 1, 4])
        for view in report["views"].values():
            self.assertEqual(view["observed"], 64)
            actual = {(logical(report, r["start"]), logical(report, r["end"]), r["mode"])
                      for r in view["checks"]}
            self.assertEqual(actual, {(a, b, m) for a, b in ram_pairs() for m in ("min", "max")})
        trace = subprocess.check_output([XUMI, HERE/"Ram.xum", "-P", "D=2", "-P", "W=2",
                                         "--events", HERE/"events.jsonl"], text=True)
        self.assertEqual(json.loads(trace.splitlines()[-1])["checked"], 12)
        directory = self.work/"ram"
        shutil.copyfile(Path(LIBERTY)/f"sg13g2_stdcell_{TYP}.lib", directory/"map.lib")
        subprocess.run(["yosys", "-q", "-p", "read_liberty -ignore_miss_func map.lib; write_verilog cells.v"],
                       cwd=directory, check=True)
        subprocess.run(["iverilog", "-g2001", "-tnull", "cells.v", "mapped.v"], cwd=directory, check=True)
        subprocess.run(["iverilog", "-g2012", "-s", "tb", "-o", "sim", "cells.v", "mapped.v", HERE/"ram_tb.sv"],
                       cwd=directory, check=True)
        output = subprocess.check_output(["vvp", "sim"], cwd=directory, text=True)
        self.assertIn("checked six reads", output)

    def test_hierarchy_and_reselection(self):
        command = [HERE/"User.xum", "--target", PROJECT, "--timing", HERE/"user.xumt",
                   "--lib", ADD/"PipeAdd.xum", "--corner"]
        fast = self.build("fast", *command, FAST)
        slow = self.build("slow", *command, SLOW)
        self.assertEqual(fast["clock"], "root")
        self.assertEqual(fast["views"][FAST]["observed"], 82)
        self.assertEqual(fast["artifacts"]["mapped.v"], slow["artifacts"]["mapped.v"])
        self.assertNotEqual(fast["views"][FAST]["max"], slow["views"][SLOW]["max"])
        self.assertTrue(all(v[0]["signal"].startswith("User.u.") for v in fast["resources"]["aliases"].values()))
        old = ["--liberty", LIBERTY, "--verify-report", self.work/"fast/report.json"]
        self.invoke(*command, SLOW, *old, result=2, diagnostic="E_STALE_REPORT")
        self.assertTrue(self.invoke(*command, FAST, *old)["verified"])

    def test_nondefault_waveform(self):
        clock = self.work/"wave.xumt"
        clock.write_text("timing for PipeAdd { clock clk = period(10.125ns, rise = 0.025ns, fall = 5.125ns) }\n")
        report = self.build("wave", *source(clock), "--corner", TYP)
        self.assertEqual(report["waveform_ns"], ["10.125", "0.025", "5.125"])

    def test_missing_and_wrong_model(self):
        cmd = [PROJECT, "--liberty", self.work, "--corner", FAST, "--out", self.work/"bad"]
        self.invoke(*cmd, result=2, diagnostic="E_MODEL")
        for c in (FAST, TYP):
            shutil.copyfile(Path(LIBERTY)/f"sg13g2_stdcell_{TYP}.lib", self.work/f"sg13g2_stdcell_{c}.lib")
        self.invoke(*cmd, result=2, diagnostic="E_CORNER")
        self.assertFalse((self.work/"bad").exists())

    def test_archive(self):
        self.build("base", *source(), "--corner", TYP)
        path = self.work/"base/report.json"
        old = ["--corner", TYP, "--liberty", LIBERTY, "--verify-report", path]
        self.invoke(*source("p1.xumt"), *old, result=2, diagnostic="E_STALE_REPORT")
        self.assertTrue(self.invoke(*source(), *old)["verified"])
        log = path.with_name(TYP+".log")
        log.write_text(log.read_text()[:-80])
        self.invoke(*source(), *old, result=2, diagnostic="E_STALE_REPORT")
        path.write_text("{}")
        self.invoke(*source(), *old, result=2, diagnostic="E_STALE_REPORT")
        path.unlink()
        self.invoke(*source(), *old, result=2, diagnostic="E_STALE_REPORT")

    def test_real_missing_path_and_log_faults(self):
        report = self.build("cut", PROJECT, "--corner", TYP)
        folder = self.work/"cut"
        meta = json.loads((folder/"design.netmap").read_bytes())
        graph = json.loads(subprocess.check_output([XUMI, ADD/"PipeAdd.xum", "--emit", "ir"]))
        constraints = lower(meta, graph, settings(report["target"]))
        view = report["views"][TYP]
        pairs = [(r["start"], r["end"]) for r in view["checks"] if r["mode"] == "min"]

        def check(log):
            return opensta.parse(log, view["token"], TYP, constraints, report["resources"]["aliases"], pairs)

        log = (folder/f"{TYP}.log").read_text()
        self.assertEqual(check(log), view)
        for old, new, code in ((view["token"], "old", "E_STALE_REPORT"),
                               ("clock clk (rise edge)", "clock clk (fall edge)", "E_EDGE"),
                               (TYP, SLOW, "E_COVERAGE"), ("0.100000", "0.110000", "E_DELAY"),
                               ("slack (MET)", "slack (VIOLATED)", "E_REPORT")):
            with self.assertRaisesRegex(ValueError, code):
                check(log.replace(old, new, 1))
        a, b = next((a, b) for a, b in pairs if logical(report, a) == "left[0]" and logical(report, b) == "total[4]")
        shutil.copyfile(Path(LIBERTY)/f"sg13g2_stdcell_{TYP}.lib", folder/"view.lib")

        def inject(sdc, missing, code):
            (folder/"design.sdc").write_text(sdc)
            result = subprocess.check_output(["sta", "-no_init", "-no_splash", "-exit", TYP+".tcl"],
                                             cwd=folder, text=True, stderr=subprocess.STDOUT)
            self.assertEqual(result.count("MISSING"), missing)
            with self.assertRaisesRegex(ValueError, code):
                check(result)

        cut = f"set_false_path -from [get_cells {a.split('/')[0]}] -to [get_pins {b}]\n"
        inject(constraints.sdc+cut, 2, "E_COVERAGE")
        line = "set_output_delay -clock clk -min -0.05 [get_ports {sum[4]}]\n"
        self.assertEqual(constraints.sdc.count(line), 1)
        inject(constraints.sdc.replace(line, ""), 1, "E_COVERAGE")
        changed = line.replace("-0.05", "-0.06")
        inject(constraints.sdc.replace(line, changed), 0, "E_DELAY")
