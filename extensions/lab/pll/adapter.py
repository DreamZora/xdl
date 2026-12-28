"""Simulate a trusted laboratory PLL project and audit generated clock objects."""
import argparse
from fractions import Fraction
from hashlib import sha256
from itertools import zip_longest
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib


HERE = Path(__file__).resolve().parent


def check(ok, code, detail):
    if not ok:
        raise ValueError(f"{code} {detail}")


def fields(item, names, context):
    check(isinstance(item, dict) and set(item) == set(names.split()), "E_FIELDS", context)


def identifier(name):
    check(isinstance(name, str) and re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", name), "E_IDENTIFIER", name)
    return name


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def run(work, *args):
    p = subprocess.run(args, cwd=work, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    check(not p.returncode, "E_TOOL", f"{args[0]} returned {p.returncode} {(p.stderr+p.stdout)[-800:]}")
    check(not p.stderr.strip(), "E_DIAGNOSTIC", f"{args[0]} {p.stderr[-800:]}")
    return p.stdout


def settings(path):
    cfg = tomllib.loads(path.read_text())
    fields(cfg, "schema device source sink derived simulation", "project")
    check(type(cfg["schema"]) is int and cfg["schema"] == 1, "E_SCHEMA", path)
    spec = tomllib.loads((HERE/"primitive.toml").read_text())
    check(cfg["device"] == spec["device"], "E_DEVICE", cfg["device"])
    for key in ("cell", "source_pin", "output_pin", "lock_pin"):
        identifier(spec[key])
    relations = cfg["derived"]
    check(type(relations) is list and len(relations) == 1, "E_CLOCK_COUNT", "expected one derived clock")
    rel, = relations
    fields(rel, "instance relation input_hz output_hz multiply phase_deg clock_owner", "derived")
    instance = identifier(rel["instance"])
    check(instance not in ("original", "sink", "fast", "locked", "rst", "q"), "E_INSTANCE", instance)
    check(rel["clock_owner"] == spec["clock_owner"], "E_CLOCK_OWNER", instance)
    check(rel["relation"] == spec["relation"] and type(rel["phase_deg"]) is int
          and rel["phase_deg"] == spec["phase_deg"], "E_RELATION", instance)
    check(all(type(rel[k]) is int and rel[k] > 0 for k in ("input_hz", "output_hz", "multiply"))
          and rel["multiply"] <= spec["multiply_max"], "E_PARAMETER", instance)
    sim = cfg["simulation"]
    fields(sim, "reference_edges gap_cycles samples", "simulation")
    edges = sim["reference_edges"]
    check(isinstance(edges,list) and len(edges) >= 2 and all(
        type(n) is int and n >= spec["lock_edges"] for n in edges)
        and type(sim["gap_cycles"]) is int and sim["gap_cycles"] >= 1,
        "E_STIMULUS", "two or more bursts with at least one missing reference")
    samples = sim["samples"]
    check(isinstance(samples,list) and len(samples) == len(edges) and all(
        isinstance(s,str) and re.fullmatch("[01]+", s)
        and len(s) == (n-spec["lock_edges"]+1)*rel["multiply"] for n,s in zip(edges,samples)),
        "E_SAMPLES", "one expected bit per generated rising edge")
    return cfg, spec | rel


def compile_unit(project, role, cfg, compiler, work):
    fields(cfg, "file libs clock inputs"+(" probe" if role == "sink" else ""), role)
    root = project.parent
    source = (root/cfg["file"]).resolve(strict=True)
    check(isinstance(cfg["libs"],list), "E_SOURCE", role)
    libs = [(root/p).resolve(strict=True) for p in cfg["libs"]]
    cmd = [compiler, "./"+source.name if source.name.startswith("-") else source.name]
    for lib in libs:
        path = os.path.relpath(lib, source.parent)
        cmd += ["--lib", "./"+path if path.startswith("-") else path]
    reports = {}
    for kind in ("signature", "timing", "v"):
        text = run(source.parent, *cmd, "--emit", kind)
        (work/f"{role}.{kind}").write_text(text)
        if kind != "v":
            reports[kind] = json.loads(text)
    sig, timing = reports["signature"], reports["timing"]
    name = identifier(sig["module"])
    clock = identifier(cfg["clock"])
    check(timing["module"] == name and len(timing["clocks"]) == 1 and not timing["unconstrained_clocks"],
          "E_CLOCK_COUNT", source)
    clk, = timing["clocks"]
    check(clk["port"] == clock and clk["direction"] == "input" and clk["sources"]
          and sig["inputs"][clock]["type"] == "clock", "E_CLOCK_SOURCE", f"{source}.{clock}")
    period = Fraction(clk["period_ns"])*1000
    check(period > 0 and period.denominator == 1 and Fraction(clk["rise_ns"]) == 0
          and Fraction(clk["fall_ns"])*2000 == period and Fraction(clk["frequency_hz"])*period == 10**12,
          "E_WAVEFORM", clock)
    # OpenSTA 2.0.17's report_clock_properties prints two fractional ns digits.
    check(period % 20 == 0 and period < 2**31-1, "E_PRECISION", f"{period} ps")
    inputs, outputs = sig["inputs"], sig["outputs"]
    for pin in (*inputs, *outputs):
        identifier(pin)
    check(all(v["width"] == 1 for v in (*inputs.values(), *outputs.values())),
          "E_INTERFACE", f"{name} requires scalar pins")
    pins = cfg["inputs"]
    check(isinstance(pins,dict) and set(pins) == set(inputs)-{clock} and all(
        v == "reset" or (type(v) is int and v in (0,1)) for v in pins.values()), "E_INPUTS", name)
    if role == "sink":
        check(cfg["probe"] in outputs, "E_PROBE", cfg["probe"])
        domain = sig["domains"].get(outputs[cfg["probe"]]["domain"], {})
        check(domain.get("clock") == clock and domain.get("edge") == "rising",
              "E_PROBE_DOMAIN", f"{name}.{cfg['probe']} requires rising({clock})")
    return dict(module=name, inputs=list(inputs), outputs=list(outputs), cfg=cfg,
                period=int(period), sources=clk["sources"],
                files={os.path.relpath(f,root):digest(f) for f in (source,*libs)})


def relation(pll, source, sink):
    root, leaf = source["cfg"]["clock"], sink["cfg"]["clock"]
    start, end = source["period"], sink["period"]
    inst = pll["instance"]
    check(root not in (inst,"original","sink","fast","locked","rst","q"), "E_INSTANCE", root)
    check(len({source["module"],sink["module"],pll["cell"],"ClockHarness","ClockTest"}) == 5,
          "E_MODULE", "module name conflict")
    check(pll["input_hz"]*start == 10**12, "E_INPUT_CLOCK", f"{root} {start} ps")
    check(pll["output_hz"]*end == 10**12 and end*pll["multiply"] == start,
          "E_RATE", f"{start} ps x{pll['multiply']} -> {end} ps")
    return dict(primary=dict(port=root, period_ps=start, source=source["sources"]),
                generated=dict(pin=f"{inst}/{pll['output_pin']}", period_ps=end,
                               multiply=pll["multiply"], phase_deg=pll["phase_deg"],
                               master=root, sink="sink/"+leaf, requirement=sink["sources"]))


def wrapper(pll, pair, source, sink, pins_only=False):
    root = pair["primary"]["port"]
    def unit(data, name, clock):
        cfg = data["cfg"]
        ports = {cfg["clock"]: clock}
        ports.update({p: "rst" if v=="reset" else f"1'b{v}" for p,v in cfg["inputs"].items()})
        if "probe" in cfg:
            ports[cfg["probe"]] = "q"
        wires = ", ".join(f".{p}({net})" for p,net in ports.items())
        return f"{data['module']} {name}({wires});"

    args = "" if pins_only else f" #(.INPUT_PS({source['period']}), .MULTIPLY({pll['multiply']}))"
    return f"""module ClockHarness({root}, rst, fast, locked, q);
    input {root}, rst;
    output fast, locked, q;
    {unit(source, "original", root)}
    {pll["cell"]}{args} {pll["instance"]}(.{pll["source_pin"]}({root}),
        .{pll["output_pin"]}(fast), .{pll["lock_pin"]}(locked));
    {unit(sink, "sink", "fast")}
endmodule
"""


def bench(sim, pair):
    period = pair["primary"]["period_ps"]
    root = pair["primary"]["port"]
    steps = []
    for n in sim["reference_edges"]:
        steps.append(f"repeat ({n}) begin #{period//2} clk=1; #{period//2} clk=0; end")
        steps.append(f"#{period*sim['gap_cycles']};")
    steps[-1] = f"#{5*period//2};"
    drive = "\n        ".join(steps)
    return f"""`timescale 1ps/1ps
module ClockTest;
    reg clk = 0, rst = 1;
    wire fast, locked, q;
    ClockHarness dut(.{root}(clk), .rst(rst), .fast(fast), .locked(locked), .q(q));
    initial begin
        {drive}
        $display("END %0d", $time);
        $finish(0);
    end
    // The testbench releases after the first reset sample of each burst.
    initial forever begin
        @(posedge fast); #2 rst = 0;
        @(negedge locked); rst = 1;
    end
    always @(posedge clk) $display("REF %0d", $time);
    always @(locked) if ($time > 0) $display("LOCK %0d %b", $time, locked);
    always @(posedge fast) begin
        $display("RISE %0d %b", $time, locked);
        #1 $display("SINK %0d %b", $time, q);
    end
    always @(negedge fast) if ($time > 0) $display("FALL %0d", $time);
endmodule
"""


def expected(pll, pair, sim):
    ref, out = pair["primary"]["period_ps"], pair["generated"]["period_ps"]
    events = {k:[] for k in ("REF","LOCK","RISE","FALL","SINK","END")}
    start = 0
    for n, samples in zip(sim["reference_edges"],sim["samples"]):
        refs = [start+ref//2+i*ref for i in range(n)]
        lock = refs[pll["lock_edges"]-1]
        events["REF"].extend([t] for t in refs)
        events["LOCK"].extend([[lock,1],[refs[-1]+ref+pll["timeout_ps"],0]])
        for i, value in enumerate(samples):
            t = lock + i*out
            events["RISE"].append([t,1])
            events["FALL"].append([t+out//2])
            events["SINK"].append([t+1,int(value)])
        start += (n+sim["gap_cycles"])*ref
    events["END"].append([refs[-1]+3*ref])
    return events


def compare(trace, want):
    real = {name:[] for name in want}
    for line in trace.splitlines():
        name, *values = line.split()
        check(name in real and all(x.isdigit() for x in values), "E_EVENT", line)
        real[name].append([int(v) for v in values])
    for name, rows in want.items():
        for i, (got, target) in enumerate(zip_longest(real[name], rows), 1):
            check(got == target, "E_EVENT", f"{name} {i} got {got} expected {target}")
    return real


def pin_library(pll, source, sink):
    cells = {pll["cell"]: ([pll["source_pin"]], [pll["output_pin"],pll["lock_pin"]]),
             source["module"]: (source["inputs"],source["outputs"]),
             sink["module"]: (sink["inputs"],sink["outputs"])}
    rows = ['library (pin_view) {', '    time_unit : "1ns";']
    for edge in ("rise","fall"):
        for kind, value in (("input",50), ("output",50), ("slew_lower",20), ("slew_upper",80)):
            rows.append(f"    {kind}_threshold_pct_{edge} : {value};")
    for cell, (inputs, outputs) in cells.items():
        rows.append(f"    cell ({cell}) {{")
        for direction, pins in (("input",inputs), ("output",outputs)):
            rows.extend(f"        pin ({p}) {{ direction : {direction}; }}" for p in pins)
        rows.append("    }")
    return "\n".join([*rows, "}", ""])


def constraints(pair):
    root, target = pair["primary"], pair["generated"]
    period = f"{root['period_ps']/1000:.3f}".rstrip("0").rstrip(".")
    return (f"create_clock -name main -period {period} [get_ports {root['port']}]\n"
            f"create_generated_clock -name derived -source [get_ports {root['port']}] "
            f"-multiply_by {target['multiply']} [get_pins {target['pin']}]\n")


def readback(work, sta, pll, pair):
    root, target = pair["primary"], pair["generated"]
    endpoints = {f"original/{root['port']}":root["port"], f"{pll['instance']}/{pll['source_pin']}":root["port"],
                 target["pin"]:"fast", target["sink"]:"fast"}
    queries = "".join(f'puts "WIRE {p} [get_full_name [get_nets -of_objects [get_pins {p}]]]"\n'
                      for p in endpoints)
    (work/"clocks.tcl").write_text("read_liberty pins.lib\nread_verilog pins.v\nlink_design ClockHarness\n"
        "source clocks.sdc\n"+queries+"report_clock_properties\nwrite_sdc -no_timestamp actual.sdc\n")
    text = run(work, sta, "-no_init", "-no_splash", "-exit", "clocks.tcl")
    (work/"clocks.log").write_text(text)
    rows = [s.split() for s in text.splitlines() if s.strip()]
    check(rows[:4] == [["WIRE",p,net] for p,net in endpoints.items()], "E_PIN_BINDING", text)
    commands = [s.split()[0] for s in (work/"clocks.sdc").read_text().splitlines() if s.strip()]
    check(commands == ["create_clock", "create_generated_clock"], "E_CLOCK_COUNT", commands)
    actual = [s for s in (work/"actual.sdc").read_text().splitlines() if s.startswith("create_")]
    period = root["period_ps"]/1000
    leaf = target["period_ps"]/1000
    expect = [["main", f"{period:.2f}", "0.00", f"{period/2:.2f}"],
              ["derived", f"{leaf:.2f}", "0.00", f"{leaf/2:.2f}", "(generated)"]]
    check(rows[6:] == expect, "E_CLOCK_REPORT", text)
    check(actual == [f"create_clock -name main -period {period:.4f} -waveform {{0.0000 {period/2:.4f}}} "
                     f"[get_ports {{{root['port']}}}]",
                     f"create_generated_clock -name derived -source [get_ports {{{root['port']}}}] "
                     f"-multiply_by {target['multiply']} [get_pins {{{target['pin']}}}]"],
          "E_CLOCK_BINDING", actual)
    return dict(version=run(work,sta,"-version").strip(), view="pin_only", report=rows[6:],
                readback=actual, path_analysis="not_run", endpoints=endpoints)


def verify(project, compiler, sta, work):
    cfg, pll = settings(project)
    model = HERE/"LabPll.sv"
    check(model.is_file(), "E_MODEL", model)
    source, sink = [compile_unit(project, role, cfg[role], compiler, work) for role in ("source","sink")]
    pair = relation(pll, source, sink)
    (work/"wrapper.v").write_text(wrapper(pll,pair,source,sink))
    (work/"pins.v").write_text(wrapper(pll,pair,source,sink,pins_only=True))
    (work/"pins.lib").write_text(pin_library(pll,source,sink))
    (work/"clocks.sdc").write_text(constraints(pair))
    (work/"test.sv").write_text(bench(cfg["simulation"], pair))
    run(work, "iverilog", "-g2012", "-s", "ClockTest", "-o", "test",
        "source.v", "sink.v", "wrapper.v", model, "test.sv")
    trace = run(work,"vvp","-N","test")
    (work/"events.log").write_text(trace)
    events = compare(trace,expected(pll,pair,cfg["simulation"]))
    sta_result = readback(work,sta,pll,pair)
    return dict(pair=pair, sdc=constraints(pair).splitlines(), events=events,
                model=digest(model), clock_check=sta_result, files=source["files"]|sink["files"],
                project=digest(project), compiler=digest(compiler), view="digital",
                synthesis="not_run", physical="not_run")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--sta", default="sta", help="OpenSTA command")
    parser.add_argument("--out", type=Path, help="new directory for raw evidence")
    args = parser.parse_args()
    try:
        sta = shutil.which(args.sta)
        check(sta, "E_TOOL", args.sta)
        if args.out:
            args.out.mkdir(parents=True)
        with TemporaryDirectory() as tmp:
            work = (args.out or Path(tmp)).resolve()
            data = verify(args.project.resolve(strict=True),args.compiler.resolve(strict=True),
                          Path(sta).resolve(),work)
            output = json.dumps(data,indent=2,sort_keys=True)
            if args.out:
                (work/"results.json").write_text(output+"\n")
            print(output)
    except (ValueError, OSError, TypeError, KeyError, IndexError, ZeroDivisionError,
            subprocess.TimeoutExpired) as exc:
        print(f"lab.pll {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
