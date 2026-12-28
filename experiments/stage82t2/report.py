"""Require physical pin coverage even if check_setup reports no warning."""
from decimal import Decimal
import json
from pathlib import Path
import re
from shutil import which

from ..stage10.analyze import validate_path
from ..stage82patch.check import digest, require, write
from ..stage82patch.oracle import fingerprint
from ..sta_probe.ihp.check import CASES
from . import HERE


def effective(text, graph, scenario, period):
    clock = (f"create_clock -name clk -period {period:.6f} -waveform {{0.000000 {period/2:.6f}}} "
             "[get_ports {clk}]")
    expect = [clock]
    for side, early, late in (("input", "0.100000", "0.200000"), ("output", "-0.050000", "0.150000")):
        for pin in graph[side+"s"]:
            selector = f"[get_ports {{{pin}}}]"
            condition = ("set_input_transition 0.050000" if side == "input" else "set_load -pin_load 0.010000")
            expect.append(condition+" "+selector)
            if pin == "wr_ready" and scenario == "missing":
                continue
            for mode, val in [("min", early), ("max", late)]:
                expect.append(f"set_{side}_delay {val} -clock [get_clocks {{clk}}] -{mode} -add_delay {selector}")
    matched = [line for line in text.splitlines() if line.startswith((
        "create_clock", "set_input", "set_output", "set_load"))]
    require(sorted(matched) == sorted(expect), "effective clock, min/max, slew or load")
    require(text.count("set_false_path") == int(scenario == "cut"), "exception")
    if scenario == "cut":
        require("set_false_path -from [get_ports {rst}] -to [get_ports {wr_ready}]" in
                " ".join(text.replace(chr(92), "").split()), "wrong exception")


def parse(text, graph, scenario):
    period = 1 if scenario == "tight" else 10
    n = 2*len(graph["pairs"])
    footer = f"END {n}\n"
    require(text.endswith(footer) and "Error:" not in text, "incomplete STA")
    header, *blocks = text[:-len(footer)].split("CHECK ")
    warnings = re.findall(r"^Warning: (.+)$", text, re.M)
    expected = ["There is 1 output port missing set_output_delay.",
                "There is 1 unconstrained endpoint."] if scenario == "missing" else []
    require(warnings == expected, warnings)
    require(re.findall(r"^CLOCK (.*)$", header, re.M) == [f"clk {period:.6f}"], "clock")
    for tag, names in (("REG", graph["regs"]), ("RISE", graph["regs"]),
                       ("PORT", ["clk", *graph["inputs"], *graph["outputs"]])):
        require(sorted(re.findall(rf"^{tag} (\S+)$", header, re.M)) == sorted(names), tag)
    observed, missing = {}, []
    expected = [(s, e, mode) for s, e in graph["pairs"] for mode in ("min", "max")]
    for key, block in zip(expected, blocks, strict=True):
        first, body = block.split("\n", 1)
        require(first == " ".join(key), first)
        if body.strip() == "MISSING":
            missing.append(list(key))
            continue
        s, e, mode = key
        observed[key] = validate_path(body, *key)
        edges = re.findall(r"^\s*([\d.]+)\s+[\d.]+\s+clock clk \(rise edge\)", body, re.M)
        require(list(map(Decimal, edges)) == [0, period if mode == "max" else 0], key)
        if "/" in e:
            require(("library setup time" if mode == "max" else "library hold time") in body, key)
    defect = scenario in ("cut", "missing")
    require(missing == ([["rst", "wr_ready", mode] for mode in ("min", "max")] if defect else []), missing[:4])
    return observed, missing, warnings


def group(values):
    result = {"pairs": len(values)//2}
    for mode in ("min", "max"):
        rows = {k: Decimal(v) for k, v in values.items() if k[-1] == mode}
        worst = min(rows, key=rows.get)
        result[mode] = dict(worst=list(worst[:2]), slack=values[worst],
                            negative=sum(v < 0 for v in rows.values()))
    return result


def scene(path, graph, design, lib, scenario):
    require(digest(path/"view.lib") == lib and digest(path/"mapped.v") == design["mapped"], "wrong inputs")
    effective((path/"effective.sdc").read_text(), graph, scenario, 1 if scenario == "tight" else 10)
    values, missing, warnings = parse((path/"sta.log").read_text(), graph, scenario)
    data = group(values)
    data.update(expected=2*len(graph["pairs"]), observed=len(values), warnings=warnings, missing=missing,
                slacks=fingerprint([[*k, v] for k, v in values.items()]),
                hashes={n: digest(path/n) for n in ("design.sdc", "effective.sdc", "check.tcl", "sta.log")})
    data["status"] = ("incomplete" if missing else "violated" if
                      any(data[k]["negative"] for k in ("min", "max")) else "met")
    if scenario == "base":
        def keys(a, b):
            yield ("Q" if "/" in a else "in")+"_"+("D" if "/" in b else "out")
            if a == "rst":
                yield "reset_D" if "/" in b else "reset_out"
            if a == "rd_post":
                yield "bypass"
        groups = {}
        for (a, b, mode), value in values.items():
            for name in keys(a, b):
                groups.setdefault(name, {})[a, b, mode] = value
        data["groups"] = {k: group(g) for k, g in groups.items()}
    return data, values


def register_bits(top, graph, modified):
    # Yosys cell IDs are local. Match actual Q wiring to the named state
    # including each row of the memory, not to sorted instance numbers.
    widths = {f"bank.cells[{i}]": 12 for i in range(6)}
    widths.update({"bank.snapshot": 12, "flow.full": 1, "flow.tag": 3, "flow.error": 1})
    if modified:
        widths["flow.bypass"] = 1
    labels = {}
    for name, width in widths.items():
        bits = top["netnames"][name]["bits"]
        require(len(bits) == width, name)
        for i, bit in enumerate(bits):
            require(bit not in labels, name)
            labels[bit] = name if width == 1 else f"{name}[{i}]"
    cells = {name: labels[top["cells"][name]["connections"]["Q"][0]] for name in graph["regs"]}
    require(len(set(cells.values())) == len(labels) == len(cells), "missing state")
    select = {cells[e.split("/")[0]] for s, e in graph["pairs"] if s == "rd_post"}
    bypass = {"flow.bypass"} | {f"bank.snapshot[{i}]" for i in range(12)}
    require(select == (bypass if modified else set()), "wrong bypass state")
    return cells


def summarize(work):
    graph = json.loads((work/"graph.json").read_bytes())
    data = json.loads((work/"design.json").read_bytes())
    top = json.loads((work/"cells.json").read_bytes())["modules"]["PatchTop"]
    data["state"] = register_bits(top, graph, work.name == "modified")
    data.update(graph=digest(work/"graph.json"), registers=len(graph["regs"]), cells=graph["cells"],
                inputs=len(graph["inputs"]), outputs=len(graph["outputs"]),
                pairs=len(graph["pairs"]), scenarios={})
    for case, lib, *_ in CASES:
        cases = ("base", "tight", "missing", "cut") if case.startswith("typ") else ("base",)
        for scenario in cases:
            key = f"{case}-{scenario}"
            result, values = scene(work/key, graph, data, lib, scenario)
            data["scenarios"][key] = result
            if scenario == "base":
                baseline = values
            elif scenario == "tight":
                require(result["max"]["negative"] > 0, "missing setup violation")
                for k, v in values.items():
                    shift = 9 if k[-1] == "max" else 0
                    require(abs(Decimal(baseline[k])-Decimal(v)-shift) <= Decimal("0.000003"), k)
            else:
                require(values == {k: v for k, v in baseline.items() if k[:2] != ("rst", "wr_ready")},
                        "unexpected coverage change")
    return data


def identity(exe):
    tools = {name: Path(which(name)) for name in ("yosys", "yosys-abc", "sta", "iverilog", "vvp")}
    return dict(compiler=digest(exe), tools={k: digest(v) for k, v in tools.items()},
                libraries={k: sha for k, sha, *_ in CASES})


def archive(out, tools, compare=False):
    result = dict(identity=tools, phases={p: summarize(out/p) for p in ("initial", "modified")})
    write(out/"results.json", result)
    if compare:
        original = json.loads((HERE/"results.json").read_bytes())
        original["identity"]["compiler"] = tools["compiler"]
        require(original == result, "results changed beyond compiler hash")
