"""Check reset use and port diagnostics in the unmodified release compiler."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from .cases import Case, projects, read, rejected, shared


def emit(work, command, fmt):
    return json.loads(subprocess.check_output([*command, "--emit", fmt], cwd=work, timeout=10))


class Scope(unittest.TestCase):
    def test_ir_and_budgets(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name, case in projects():
                with self.subTest(name=name):
                    cmd = case.command(work)
                    graph = emit(work, cmd, "ir")
                    top = graph.get("top") or graph["module"]
                    definitions = graph.get("definitions", {top: graph})
                    root = definitions[top]
                    pins = {r.pin for r in case.domains.values()} | set(case.extra_pins)
                    self.assertEqual(pins, {p for p, s in root["signals"].items() if s["port_role"] == "reset"})
                    registers = {dom: {} for dom in case.domains}
                    bindings = []

                    def walk(unit, path, owners, ports):
                        for local, dom in unit["domains"].items():
                            owner = owners[local]
                            reset = dom["reset"]
                            if owner not in case.domains:
                                self.assertIsNone(reset)
                                continue
                            want = case.domains[owner]
                            self.assertEqual((ports[dom["clock"]], dom["edge"]), (want.clock, want.edge))
                            self.assertEqual(ports[reset["signal"]], want.pin)
                            self.assertEqual(reset["active_high"], want.high)
                            self.assertEqual(reset["mode"], want.mode)
                            self.assertEqual(reset["priority"], "before_update")
                            self.assertEqual(reset["release_stages"], 2 if want.mode == "async_sync" else 0)
                        for k, s in unit["signals"].items():
                            if s["role"] == "register":
                                owner = owners[s["domain"]]
                                self.assertEqual("reset_value" in s, owner in case.domains)
                                if owner in case.domains:
                                    registers[owner][path + k] = s["width"]
                        for instance, call in unit.get("instances", {}).items():
                            child = definitions[call["definition"]]
                            at = path + instance
                            controls = {p: ports[q] for p, q in call["controls"].items()}
                            mapping = {d: owners[call.get("domains", {}).get(d, call["domain"])]
                                       for d in child["domains"]}
                            for p, port in child["signals"].items():
                                if port["port_role"] == "clock":
                                    bindings.append((top + "." + at, p, controls[p]))
                            walk(child, at + ".", mapping, controls)

                    walk(root, "", {d: d for d in root["domains"]}, {p: p for p in root["signals"]})
                    self.assertEqual(registers, {d: r.registers for d, r in case.domains.items()})
                    if name == "ram":
                        cells = root["memories"]["cells"]
                        self.assertEqual((cells["domain"], cells["read"]["latency"], cells["width"]),
                                         ("default", 1, 8))
                        self.assertIsNotNone(cells["write"])
                    self.check_timing(work, cmd, root, pins, bindings)

    def check_timing(self, work, cmd, root, pins, bindings):
        # Constrain every normal I/O first. Each subsequent run changes only one port.
        io = root["signals"]
        clocks = sorted(p for p, s in io.items() if s["port_role"] == "clock")
        lines = [f"timing for {root['module']} {{"]
        for i, clock in enumerate(clocks, 1):
            lines.append(f"    clock {clock} = {10*i}ns")
        data = {p: s for p, s in io.items() if s["port_role"] == "data"}
        for port, s in data.items():
            clock = root["domains"][s["domain"]]["clock"]
            lines.append(f"    {s['role']} {port} relative rising({clock}) min 0.1ns max 0.2ns")
        path = work / "base.xdlt"
        path.write_text("\n".join(lines + ["}", ""]))
        timed = [*cmd, "--timing", path.name]
        report = emit(work, timed, "timing")
        self.assertEqual(report["sta"], "not_run")
        self.assertEqual(report["unconstrained_clocks"], [])
        self.assertCountEqual(report["unconstrained_io"], pins)
        self.assertCountEqual([(b["instance"], b["port"], b["root_port"]) for b in report["clock_bindings"]],
                              bindings)
        self.assertCountEqual([b["port"] for b in report["io_budgets"]], data.keys())
        for budget in report["io_budgets"]:
            self.assertEqual((budget["min_ns"], budget["max_ns"]), ("1/10", "1/5"))
        for pin in sorted(pins):
            for clock in clocks:
                line = f"    input {pin} relative rising({clock}) min 0.1ns max 0.2ns"
                path.write_text("\n".join(lines + [line, "}", ""]))
                diagnostic = rejected(work, [*timed, "--emit", "timing"], "E_TIMING_TARGET")
                self.assertIn(f"base.xdlt:{len(lines)+1}:11: E_TIMING_TARGET:", diagnostic)
                self.assertIn(f"expected a data input port, got {root['module']}.{pin} ", diagnostic)

    def test_illegal_sharing_and_hierarchy(self):
        source = shared()
        for name, text in {
            "sync": source.replace("async_sync", "sync"),
            "async": source.replace("async_sync", "async"),
            "mixed": shared("rising(cb) reset sync high(rst)"),
            "opposite": shared("rising(cb) reset async_sync low(rst)"),
            "same_edge": shared("rising(ca) reset async_sync high(rst)"),
        }.items():
            with self.subTest(name=name):
                self.check_error({"Shared.xdl": text}, "incompatible sharing of reset rst")
        for reset in ("async low", "sync high"):
            with self.subTest(reset=reset):
                self.check_error({"Pair.xdl": read("Pair"), "Lane.xdl": read("Lane").replace("sync low", reset)},
                                 "a.clear_n requires reset " + reset)
        self.check_error({"Short.xdl": read("Short").replace("drive q = held", "drive q = rst | held")},
                         "reset used as data")

    def check_error(self, sources, reason):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            cmd = Case(sources, {}).command(work)
            for fmt in ("ir", "timing"):
                self.assertIn(reason, rejected(work, [*cmd, "--emit", fmt], "E_RESET"))


class Archive(unittest.TestCase):
    def test_candidate_roles(self):
        archive = json.loads(Path(__file__).with_name("results.json").read_bytes())
        b, c = archive["input"], archive["reset"]
        self.assertEqual((len(c["accepted"]), sum(c["rejected"].values())), (7, 35))
        self.assertEqual(b["accepted"], {**c["accepted"], "data.rst rising(clk)": "data",
                                          "data.rst falling(clk)": "data"})
        self.assertEqual(c["rejected"], {**b["rejected"], "data": 2})
        self.assertEqual(c["accepted"]["children_sync.wipe_n rising(sys_clk)"], [4, 0])
        self.assertEqual(c["accepted"]["ram.rst rising(clk)"], [0, 1])
        self.assertEqual([sum(parts) for parts in zip(*c["accepted"].values())], [19, 1])
