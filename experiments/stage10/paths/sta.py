"""Run exact path checks on real projects without assuming global I/O coverage."""
from decimal import Decimal
import re
from time import perf_counter

from ...project_manifest.__main__ import digest as identity
from ...stage7d.measure import digest
from ...syntax.verify_rtl import run
from ..analyze import TCL, validate_path
from ..constraints import ns
from . import BUSES, paths


def constraints(unit, timing):
    buses = BUSES if unit == "TileQueue" else {}
    if (timing["format"] != "xumi-timing-v1" or timing["instance"] != unit
            or timing["scenario"] != "default" or timing["unconstrained_clocks"]
            or timing["exceptions"] or any(b["root_port"] != "clk" for b in timing["clock_bindings"])):
        raise ValueError("unsupported Timing IR")
    clock, = timing["clocks"]
    period, rise, fall = [ns(clock[key+"_ns"]) for key in ("period", "rise", "fall")]
    if (clock["port"], clock["bit"], period, rise, fall) != ("clk", 0, "10", "0", "5"):
        raise ValueError("unexpected clock")
    lines = [f"create_clock -name clk -period {period} -waveform {{{rise} {fall}}} [get_ports {{clk}}]"]
    seen = set()
    for io in timing["io_budgets"]:
        port, direction, width = io["port"], io["direction"], io["width"]
        if (port in seen or buses.get(port) != (direction, width)
                or io["clock"] != "clk" or io["edge"] != "rising"):
            raise ValueError("unexpected or duplicate budget")
        seen.add(port)
        for bit in range(width):
            for mode in ("min", "max"):
                delay = ns(io[mode+"_ns"])
                lines.append(f"set_{direction}_delay -clock clk -{mode} {delay} [get_ports {{{port}[{bit}]}}]")
    if seen != buses.keys() or seen.intersection(timing["unconstrained_io"]):
        raise ValueError("missing I/O budget")
    return "\n".join(lines)+"\n"


def checks(unit, aliases, ff):
    def name(key, role):
        row = aliases[key]
        return row["cell"]+"/"+ff[role] if "cell" in row else key

    return {(a, b, mode): (name(a, "output"), name(b, "data"))
            for a, b in paths(unit) for mode in ("min", "max")}


def program(unit, scene, expected, token, config):
    pins = " ".join(f"{{{a}}} {{{b}}}" for (_, _, mode), (a, b) in expected.items() if mode == "min")
    lines = [f"puts {{INPUT {token}}}", "read_liberty map.lib", "read_verilog mapped.v",
             f"link_design {unit}", f"read_sdc {scene}.sdc", f"set pairs {{{pins}}}"]
    if unit == "TileQueue":
        lines.extend([f"set_input_transition {ns(config['input_transition_ns'])} [get_ports {{a_in[*] b_in[*]}}]",
                      f"set_load {ns(config['output_load_pf'])} [get_ports {{a_tile[*] b_tile[*]}}]"])
    # Reuse the clock report, register inventory and Tcl pin/path queries in 10a.
    body = TCL.read_text()
    lines.append(body[body.index("foreach c [get_clocks *]"):])
    return "\n".join(lines)


def readback(log, token, registers, expected):
    if ("Error:" in log or "Warning:" in log or not log.startswith(f"INPUT {token}\n")
            or not log.endswith(f"END {len(expected)}\n")):
        raise ValueError(f"incomplete or stale report: {log[:400]}")
    header, *blocks = log.split("CHECK ")
    clocks = re.findall(r"^CLOCK (.+)$", header, re.M)
    wave = re.findall(r"^clk\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)$", header, re.M)
    if clocks != ["clk 10.000000"] or [list(map(Decimal, row)) for row in wave] != [[10, 0, 5]]:
        raise ValueError("wrong clock or waveform")
    for tag in ("REG", "RISE"):
        cells = re.findall(rf"^{tag} (\S+)$", header, re.M)
        if len(cells) != len(registers) or set(cells) != registers:
            raise ValueError(f"{tag} disagrees with the mapped register set")
    slacks, reports = {}, {}
    for (key, (a, b)), block in zip(expected.items(), blocks, strict=True):
        line, report = block.split("\n", 1)
        if line != f"{a} {b} {key[2]}":
            raise ValueError(f"unexpected pin order for {key}")
        if report.splitlines()[0] != "MISSING":
            slacks[key] = validate_path(report, a, b, key[2])
            reports[key] = block.split("\nEND ")[0]
    return slacks, reports


def analyze(work, evidence, meta, target, registers, aliases, files):
    unit = meta["top"]
    expected = checks(unit, aliases, target.primitive.config)
    base = constraints(unit, meta["timing"])
    pair = next(k[:2] for k in expected if "cell" in aliases[k[0]])
    cell = aliases[pair[0]]["cell"]
    destination = expected[*pair, "min"][1]
    selector = "get_pins" if "/" in destination else "get_ports"
    cut = f"set_false_path -from [get_cells {cell}] -to [{selector} {{{destination}}}]\n"
    cases = {"base": (base, set()), "cut": (base + cut, {k for k in expected if k[:2] == pair})}
    if unit == "TileQueue":
        gone = {k for k in expected if k[1] == "a_tile[0]"}
        cases["omit"] = ("".join(s for s in base.splitlines(keepends=True) if "{a_tile[0]}" not in s), gone)
    scenes, elapsed = {}, {}
    config = target.toolchain.config
    for name, (sdc, absent) in cases.items():
        if digest(work/"mapped.v") != files["mapped.v"]:
            raise ValueError("not the frozen mapped netlist")
        (work/f"{name}.sdc").write_text(sdc)
        inputs = identity([files, config, name, sdc, digest(TCL), aliases])
        (work/f"{name}.tcl").write_text(program(unit, name, expected, inputs, config))
        start = perf_counter()
        log = run(work, "sta", "-no_init", "-no_splash", "-exit", f"{name}.tcl", timeout=240)
        elapsed[name] = perf_counter() - start
        (work/f"{name}.log").write_text(log)
        slacks, reports = readback(log, inputs, registers, expected)
        missing = expected.keys() - slacks.keys()
        if missing != absent:
            raise ValueError(f"{name}: unexpected coverage change {sorted(missing ^ absent)}")
        scenes[name] = dict(token=inputs, sdc=digest(work/f"{name}.sdc"), log=digest(work/f"{name}.log"),
                            expected=len(expected), observed=len(slacks), missing=sorted(missing))
        if name == "base":
            reference = slacks
            details = ["launch\tcapture\tlaunch_pin\tcapture_pin\tmin_ns\tmax_ns"]
            for a, b in paths(unit):
                details.append("\t".join((a, b, *expected[a, b, "min"], slacks[a, b, "min"], slacks[a, b, "max"])))
            (evidence/"slack.tsv").write_text("\n".join(details)+"\n")
            for mode in ("min", "max"):
                sample = [k for k in expected if k[2] == mode]
                worst = min(sample, key=lambda k: Decimal(slacks[k]))
                scenes[name][mode] = dict(pair=worst[:2], slack_ns=slacks[worst],
                                          violations=sum(Decimal(slacks[k]) < 0 for k in sample))
                (evidence/f"{mode}.txt").write_text("CHECK "+reports[worst].rstrip()+"\n")
        elif slacks != {k: v for k, v in reference.items() if k not in absent}:
            raise ValueError(f"{name}: unexpected change on intact paths")
    return scenes, elapsed
