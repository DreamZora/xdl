"""Compare independently named timing points, including real tool counterexamples."""

from copy import deepcopy
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest

from experiments.constraints.relations import CHAINS, HERE as P0
from xumi_tools.clockpaths import model, sta
from xumi_tools.timing import LIBRARIES, TYPICAL

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LEVEL = ROOT/"examples/clocks/level.xum"
EVENT = ROOT/"examples/storage/event.xum"
COMPILER = Path(os.getenv("XUMI_COMPILER", "target/release/xumi")).resolve()
LIBERTY = os.getenv("XUMI_LIBERTY")
FAST, TYP, SLOW = LIBRARIES


def load(path):
    return json.loads(path.read_bytes())


def level(name):
    relation = "unknown" if name == "level" else "generated"
    return [LEVEL, "--timing", HERE/f"{name}.xumt", "--relation", HERE/f"{relation}.toml"]


def event(kind):
    file = "divided" if kind == "generated" else "inputs"
    return [EVENT, "--timing", P0/f"{file}.xumt", "--relation", HERE/f"{kind}.toml"]


def imported():
    return [HERE/"Pair.xum", "--timing", HERE/"pair.xumt", "--relation", HERE/"pair.toml",
            "--library", f"local.links={HERE/'Links.xum'}"]


def invoke(command, *args, status=0):
    proc = subprocess.run([sys.executable, "-m", "xumi_tools.clockpaths", "--compiler", COMPILER,
                           "--liberty", LIBERTY, *command, *args], text=True, capture_output=True, timeout=120)
    if proc.returncode != status:
        raise AssertionError(f"expected {status}, got {proc.returncode}: {proc.stderr} {proc.stdout}")
    return json.loads(proc.stderr if status == 2 else proc.stdout)


def readback(report, log, effective):
    return sta.readback(log, effective, report["views"][TYP]["token"], TYP,
                        report["clocks"], report["chains"])


def logical(report):
    """Only the independent P0 logical endpoints identify equivalent observations."""
    names = {chain[-1]: name for name, chain in CHAINS.items()}
    points = {}
    missing = []
    for row in report["views"][TYP]["points"]:
        key = names[row["chain"].split(".")[-1]]
        index = f"{key}.{row['stage']}.{row['mode']}"
        if row["status"] == "waived":
            missing.append(index)
        else:
            points[index] = dict(launch_ns=Decimal(row["launch_ns"]), capture_ns=Decimal(row["capture_ns"]),
                                 slack_ns=row["slack_ns"], status=row["status"])
    return points, sorted(missing)


def table(reports):
    columns = ["chain", "stage", "mode", "start", "end", "status", "launch_ns", "capture_ns", "slack_ns"]
    result = ["\t".join(["case", "corner", *columns])]
    for name, report in sorted(reports.items()):
        for corner, view in sorted(report["views"].items()):
            for point in view["points"]:
                fields = [str(point.get(k, "-")) for k in columns]
                result.append("\t".join([name, corner, *fields]))
    return "\n".join(result)+"\n"


class Inputs(unittest.TestCase):
    def test_stage15_still_rejects_two_clocks(self):
        with TemporaryDirectory() as tmp:
            args = [sys.executable, "-m", "xumi_tools.timing", LEVEL, "--compiler", COMPILER,
                    "--target", ROOT/"examples/stage10/xumi.toml", "--timing", HERE/"level.xumt",
                    "--export-only", "--out", tmp]
            proc = subprocess.run(args, text=True, capture_output=True, timeout=30)
            self.assertEqual(proc.returncode, 2)
            self.assertEqual(json.loads(proc.stderr)["code"], "E_CLOCK")
            self.assertFalse((Path(tmp)/"report.json").exists())

    def test_wrong_ratio_and_missing_clock(self):
        meta = json.loads(subprocess.check_output([COMPILER, LEVEL, "--timing", HERE/"generated.xumt",
                                                   "--emit", "netmap"]))
        spec = tomllib.loads((HERE/"generated.toml").read_text())
        self.assertEqual(model.clocks(meta, spec)["clk_dst"]["period"], "20")
        for changed in (dict(divide_by=4), dict(source="clk_dst", target="clk_src")):
            with self.assertRaisesRegex(ValueError, "E_GENERATED"):
                model.clocks(meta, spec | changed)
        meta["timing"]["clocks"].pop()
        with self.assertRaisesRegex(ValueError, "E_CLOCK"):
            model.clocks(meta, spec)

    def test_exact_waiver(self):
        command = [COMPILER, EVENT, "--timing", P0/"inputs.xumt"]
        meta, graph = (json.loads(subprocess.check_output([*command, "--emit", fmt])) for fmt in ("netmap", "ir"))
        spec = tomllib.loads((HERE/"asynchronous.toml").read_text())
        clocks = model.clocks(meta, spec)
        bad = (dict(waive=["*"]), dict(reason=" "), dict(waive=spec["waive"]*2),
               dict(waive=["EventBridge.xumi$link$req_sync$meta -> EventBridge.link$req_sync"]))
        for change in bad:
            with self.assertRaisesRegex(ValueError, "E_WAIVER"):
                model.chains(meta, graph, clocks, spec | change)


@unittest.skipUnless(LIBERTY, "set XUMI_LIBERTY to run mapping, OpenSTA and Icarus")
class Hardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = Path(tmp.name)
        cls.reports = {}
        all_corners = [arg for name in LIBRARIES for arg in ("--corner", name)]
        cases = [
            ("level", level("level"), 3),
            ("level-async", [*level("level")[:-1], HERE/"level-async.toml"], 0),
            ("divide", level("generated"), 0),
            ("tight", [*level("tight"), *all_corners], 1),
            ("unknown", event("unknown"), 3),
            ("asynchronous", event("asynchronous"), 3),
            ("generated", event("generated"), 0),
            ("imported", imported(), 0),
        ]
        for label, command, status in cases:
            directory = cls.work/label
            invoke(command, "--out", directory, status=status)
            cls.reports[label] = load(directory/"report.json")

    def test_all_mapped_observations(self):
        result = table(self.reports)
        self.assertEqual(len(result.splitlines()), 89)
        # Independent raw inspection renumbered only the mapped cells of Pair.
        # Apply the measured permutation to the old pins, never to the observations.
        pins = {60: 67, 61: 66, 62: 65, 64: 61, 66: 63, 67: 64, 68: 73, 69: 72,
                70: 71, 71: 70, 72: 69, 73: 68}
        self.assertEqual(len(set(pins.values())), len(pins))
        original = (HERE/"paths.tsv").read_text().splitlines(keepends=True)
        expected = "".join(re.sub(r"dut/g(\d+)/", lambda m: f"dut/g{pins[int(m[1])]}/", line)
                           if line.startswith("imported\t") else line for line in original)
        self.assertEqual(result, expected)

    def test_unequal_duty_and_falling_edge(self):
        report = self.reports["level"]
        self.assertEqual(report["status"], "unresolved")
        self.assertEqual(len(report["unresolved"]), 1)
        self.assertEqual(report["full_design"], "not_run")
        self.assertIn("data_in", report["unconstrained_io"])
        self.assertEqual(report["chains"][0]["edges"], ["rising", "falling", "falling"])
        points = report["views"][TYP]["points"]
        self.assertEqual([p["interval_fs"] for p in points], [-7000000, 3000000, 0, 10000000])
        divided = self.reports["divide"]
        self.assertEqual(report["artifacts"]["mapped.v"], divided["artifacts"]["mapped.v"])
        self.assertEqual([p["interval_fs"] for p in divided["views"][TYP]["points"]],
                         [0, 10000000, 0, 20000000])

    def test_only_first_stage_can_be_waived(self):
        report = self.reports["level-async"]
        self.assertEqual(report["status"], "checked")
        self.assertEqual(report["unresolved"], [])
        self.assertEqual([row["status"] for row in report["views"][TYP]["points"]],
                         ["waived", "waived", "MET", "MET"])
        self.assertEqual(report["views"][TYP]["points"][2:], self.reports["level"]["views"][TYP]["points"][2:])

    def test_compare_previous_p0_observations(self):
        records = load(P0/"results.json")["branches"]["rtlil"]["runs"]
        for name, checked in (("unknown", 16), ("asynchronous", 12), ("generated", 16)):
            report = self.reports[name]
            self.assertEqual(report["views"][TYP]["observed"], checked)
            self.assertEqual(logical(report), (records[name]["checks"], sorted(records[name]["waived"])))
            self.assertEqual(len(report["unresolved"]), {"unknown": 4, "asynchronous": 2, "generated": 0}[name])

    def test_logical_import_and_renamed_clocks(self):
        report = self.reports["imported"]
        binding, = report["sources"]["bindings"]
        self.assertEqual([binding[k] for k in ("key", "library", "local")],
                         ["local.links", "Links", "Crossings"])
        for chain in report["chains"]:
            self.assertEqual(chain["instance"], "Pair.crossing")
            self.assertEqual(set(chain["clocks"]), {"ws", "rd"})
            self.assertEqual(Path(chain["file"]).name, "event.xum")
        self.assertEqual(logical(report), logical(self.reports["generated"]))
        row = invoke(imported()[:-2], "--out", self.work/"no-library", status=2)
        self.assertIn("local.links", row["error"])

    def test_negative_slacks(self):
        report = self.reports["tight"]
        self.assertEqual(report["status"], "violated")
        expected = {FAST: ["-0.088108"], TYP: ["-0.183274", "-0.072752"], SLOW: ["-0.363849", "-0.245978"]}
        for corner, limits in expected.items():
            view = report["views"][corner]
            self.assertEqual(view["violations"], len(limits))
            errors = [p for p in view["points"] if p["status"] == "VIOLATED"]
            self.assertEqual([p["slack_ns"] for p in errors], limits)
            self.assertTrue(all(p["mode"] == "max" for p in errors))

    def test_actual_divider_and_synchronized_behavior(self):
        folder = self.work/"divide"
        shutil.copyfile(Path(LIBERTY)/f"sg13g2_stdcell_{TYP}.lib", folder/"map.lib")
        subprocess.run(["yosys", "-q", "-p", "read_liberty -ignore_miss_func map.lib; write_verilog -noattr cells.v"],
                       cwd=folder, check=True)
        design = ["cells.v", "mapped.v", "board.v"]
        subprocess.run(["iverilog", "-g2001", "-tnull", *design], cwd=folder, check=True)
        subprocess.run(["iverilog", "-g2012", "-s", "Edges", "-o", "sim", *design, HERE/"edges.sv"],
                       cwd=folder, check=True)
        log = subprocess.check_output(["vvp", "sim"], cwd=folder, text=True, timeout=15)
        times = list(range(15000, 86000, 10000))
        for label, wanted in (("SOURCE", times), ("RISE", times[::2]), ("FALL", times[1::2])):
            self.assertEqual(list(map(int, re.findall(rf"^{label} (\d+)$", log, re.M))), wanted)
        self.assertEqual(re.findall("^DATA (.+)$", log, re.M), ["10", "10", "10", "11"])

    def test_stale_and_corrupt(self):
        path = self.work/"generated"/"report.json"
        self.assertEqual(invoke(event("generated"), "--verify-report", path)["status"], "checked")
        self.assertEqual(invoke(event("unknown"), "--verify-report", path, status=2)["code"], "E_STALE")
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)/"copy"
            shutil.copytree(path.parent, dest)
            (dest/f"{TYP}.log").write_text("END\n")
            row = invoke(event("generated"), "--verify-report", dest/path.name, status=2)
            self.assertEqual(row["code"], "E_STALE")

    def test_physical_guardrails(self):
        path = self.work/"divide"
        report = self.reports["divide"]
        board = load(path/"board.json")["modules"]["XumiClockBoard"]
        module = load(path/"cells.json")["modules"]["LevelBridge"]
        board["cells"]["divider"]["connections"]["D"] = board["cells"]["divider"]["connections"]["Q"]
        with self.assertRaisesRegex(ValueError, "E_BOARD"):
            model.verify_board(board, "LevelBridge", module["ports"], report["relation"])
        for code, field in (("E_EDGE", "CLK"), ("E_PATH", "D"), ("E_MARKER", "ASYNC_REG")):
            changed = deepcopy(module)
            reg = report["chains"][0]["cells"][1]
            if field == "ASYNC_REG":
                del changed["netnames"]["sampled"]["attributes"][field]
            else:
                changed["cells"][reg]["connections"][field] = module["ports"]["clk_dst"]["bits"]
            with self.assertRaisesRegex(ValueError, code):
                model.bind(changed, deepcopy(report["chains"]))

    def inject(self, name, code, missing, change, *, netlist=False):
        report = self.reports[name]
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for file in ("board.v", "mapped.v", "design.sdc", f"{TYP}.tcl"):
                shutil.copyfile(self.work/name/file, folder/file)
            shutil.copyfile(Path(LIBERTY)/f"sg13g2_stdcell_{TYP}.lib", folder/"view.lib")
            file = folder/("mapped.v" if netlist else "design.sdc")
            changed = change(file.read_text())
            self.assertNotEqual(changed, file.read_text())
            file.write_text(changed)
            log = subprocess.check_output(["sta", "-no_init", "-no_splash", "-exit", f"{TYP}.tcl"],
                                          cwd=folder, text=True, stderr=subprocess.STDOUT, timeout=30)
            self.assertEqual(log.count("MISSING"), missing)
            with self.assertRaisesRegex(ValueError, code):
                readback(report, log, (folder/"effective.sdc").read_text())

    def test_real_lost_paths_and_wider_waivers(self):
        group = "set_clock_groups -asynchronous -group [get_clocks clk_src] -group [get_clocks clk_dst]\n"
        self.inject("unknown", "E_COVERAGE", 8, lambda text: text+group)
        self.inject("asynchronous", "E_COVERAGE", 8, lambda text: text+group)
        self.inject("asynchronous", "E_COVERAGE", 0, lambda text: text.replace("/CLK]", "/Q]"))
        req = next(c for c in self.reports["asynchronous"]["chains"] if c["key"].endswith("req_sync"))
        _, a, b = req["cells"]
        cut = f"set_false_path -from [get_pins dut/{a}/CLK] -to [get_pins dut/{b}/D]\n"
        self.inject("asynchronous", "E_COVERAGE", 6, lambda text: text+cut)

    def test_real_clock_overwrite_ratio_and_edge(self):
        extra = "create_clock -name clk_dst -period 20 [get_pins divider/Q]\n"
        self.inject("generated", "E_CLOCK", 0, lambda text: text+extra)
        self.inject("generated", "E_CLOCK", 0, lambda text: text.replace("-divide_by 2", "-divide_by 4"))
        self.inject("generated", "E_SDC", 0,
                    lambda text: text.replace("get_pins divider/CLK", "get_ports clk_src"))
        cell = self.reports["level"]["chains"][0]["cells"][1]
        pattern = rf"(sg13g2_dfrbpq_1 {cell} \(\s+\.CLK\()\w+\)"
        self.inject("level", "E_EDGE", 0, lambda text: re.sub(pattern, r"\1clk_dst)", text), netlist=True)
