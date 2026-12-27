"""Join two L0 reports at an explicitly modelled, zero-phase clock output."""
from fractions import Fraction
from itertools import zip_longest
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..project_manifest.__main__ import digest, invoke
from ..project_manifest.targets import resolve
from . import EXAMPLES, HERE, hash_file, identifier, model, require


def relation(pll, source, sink):
    scope = f"{source['source']}.clk -> {pll['instance']}/{pll['output_pin']} -> {sink['source']}.clk"
    require(pll["relation"] == "multiply" and pll["phase_deg"] == 0, "E_RELATION", scope)
    require(pll["clock_owner"] == "adapter", "E_CLOCK_OWNER", scope)
    ratio = pll["multiply"]
    require(type(ratio) is int and 1 <= ratio <= pll["multiply_max"], "E_PARAMETER", scope)
    require(len(source["clocks"]) == len(sink["clocks"]) == 1, "E_CLOCK_COUNT", scope)
    main, consumer = source["clocks"][0], sink["clocks"][0]
    values = []
    for clk in (main, consumer):
        period = Fraction(clk["period_ns"]) * 1000
        require(clk["port"] == "clk" and period.denominator == 1 and period > 0 and
                Fraction(clk["rise_ns"]) == 0 and Fraction(clk["fall_ns"])*2000 == period and
                Fraction(clk["frequency_hz"])*period == 10**12, "E_WAVEFORM", scope)
        values.append(int(period))
    source_ps, sink_ps = values
    scope += f", source {source_ps} ps, sink {sink_ps} ps, input {pll['input_hz']} Hz, x{ratio}"
    require(pll["input_hz"]*source_ps == 10**12, "E_INPUT_CLOCK", scope)
    require(pll["output_hz"] == ratio*pll["input_hz"] and sink_ps*ratio == source_ps and
            sink_ps % 2 == 0, "E_RATE", scope)
    for key in ("cell", "instance", "source_pin", "output_pin", "lock_pin"):
        identifier(pll[key])
    output = pll["instance"] + "/" + pll["output_pin"]
    return dict(primary=dict(port="clk", period_ps=source_ps, source=main["sources"]),
                generated=dict(pin=output, period_ps=sink_ps, multiply=ratio, phase_deg=0,
                               master="clk", sink="sink/clk", requirement=consumer["sources"]))


def constraints(pair):
    source = pair["primary"]
    target = pair["generated"]
    require(source["period_ps"] % 1000 == 0, "E_PRECISION", source)
    return (f"create_clock -name main -period {source['period_ps']//1000} [get_ports clk]\n"
            f"create_generated_clock -name derived -source [get_ports clk] "
            f"-multiply_by {target['multiply']} [get_pins {target['pin']}]\n")


def harness(pll, pair, *, pins_only=False):
    # OpenSTA reads the structural view, with the same connection names.
    params = (f" #(.INPUT_PS({pair['primary']['period_ps']}), "
              f".MULTIPLY({pair['generated']['multiply']}))")
    return f"""module ClockHarness(clk, rst, fast, locked, q);
    input clk, rst;
    output fast, locked, q;
    wire slow_q;
    SampleTop original(.clk(clk), .rst(rst), .enable(1'b1), .data(1'b1), .q(slow_q));
    {pll['cell']}{'' if pins_only else params} {pll['instance']}(.{pll['source_pin']}(clk),
        .{pll['output_pin']}(fast), .{pll['lock_pin']}(locked));
    FastToggle sink(.clk(fast), .rst(rst), .q(q));
endmodule
"""


def verify_events(lines):
    # Independent schedule in ps. Every reference after acquisition launches
    # exactly four complete cycles. One withheld reference loses lock.
    expected = {
        "REF": [[t] for t in (*range(10000, 111000, 20000), *range(190000, 271000, 20000))],
        "LOCK": [[50000, 1], [130001, 0], [230000, 1], [290001, 0]],
        "RISE": [], "FALL": [], "SINK": [], "END": [[330000]],
    }
    for start, cycles in ((50000, 16), (230000, 12)):
        for i in range(cycles):
            edge = start + 5000*i
            expected["RISE"].append([edge, 1])
            expected["FALL"].append([edge+2500])
            expected["SINK"].append([edge+1, i % 2])
    real = {k: [] for k in expected}
    for line in lines:
        name, *values = line.split()
        require(name in expected and all(x.isdigit() for x in values), "E_EVENT", line)
        real[name].append([int(x) for x in values])
    for name, want in expected.items():
        for index, (got, required) in enumerate(zip_longest(real[name], want), 1):
            require(got == required, "E_EVENT", f"{name} {index} actual {got} expected {required}")
    return real


def pin_library(pll):
    """No timing data. This view only exposes unit and object identity."""
    cells = {pll["cell"]: ([pll["source_pin"]], [pll["output_pin"], pll["lock_pin"]]),
             "FastToggle": (["clk", "rst"], ["q"]),
             "SampleTop": (["clk", "rst", "enable", "data"], ["q"])}
    rows = ['library (pin_view) {', '    time_unit : "1ns";']
    for edge in ("rise", "fall"):
        for kind, value in (("input", 50), ("output", 50), ("slew_lower", 20), ("slew_upper", 80)):
            rows.append(f"    {kind}_threshold_pct_{edge} : {value};")
    for cell, (inputs, outputs) in cells.items():
        rows.append(f"    cell ({cell}) {{")
        for direction, pins in (("input", inputs), ("output", outputs)):
            rows.extend(f"        pin ({pin}) {{ direction : {direction}; }}" for pin in pins)
        rows.append("    }")
    return "\n".join([*rows, "}", ""])


def check_sdc(work, pll, pair, sta):
    (work/"pins.lib").write_text(pin_library(pll))
    (work/"pins.v").write_text(harness(pll, pair, pins_only=True))
    (work/"clocks.tcl").write_text("""read_liberty pins.lib
read_verilog pins.v
link_design ClockHarness
source clocks.sdc
report_clock_properties
write_sdc actual.sdc
""")
    report = invoke(work, [sta, "-no_init", "-no_splash", "-exit", "clocks.tcl"]).decode()
    lines = [line.split() for line in report.splitlines() if line.strip()]
    require(lines[2:] == [["main", "20.00", "0.00", "10.00"],
                         ["derived", "5.00", "0.00", "2.50", "(generated)"]], "E_CLOCK_REPORT", report)
    actual = [s for s in (work/"actual.sdc").read_text().splitlines() if s.startswith("create_")]
    require(len(actual) == 2 and "[get_ports {clk}]" in actual[0] and
            actual[1] == "create_generated_clock -name derived -source [get_ports {clk}] "
            "-multiply_by 4 [get_pins {" + pair["generated"]["pin"] + "}]",
            "E_CLOCK_BINDING", actual)
    return dict(version=invoke(work, [sta, "-version"]).decode().strip(),
                view="pin_only", report=lines[2:], readback=actual, path_analysis="not_run")


def check(compiler, sta=None, keep=None):
    target = resolve(EXAMPLES/"xdl.toml")
    pll = target.primitive.config["pll"]
    require(pll["device"] == target.device.name, "E_DEVICE", pll["instance"])
    library = model(target, pll)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        reports = []
        for top, libs in (("SampleTop", ["--lib", "SampleReg.xdl"]), ("FastToggle", [])):
            cmd = [compiler, top+".xdl", *libs]
            reports.append(json.loads(invoke(EXAMPLES, cmd, "--emit", "timing")))
            (work/(top+".v")).write_bytes(invoke(EXAMPLES, cmd, "--emit", "v"))
        pair = relation(pll, *reports)
        (work/"wrapper.v").write_text(harness(pll, pair))
        (work/"clocks.sdc").write_text(constraints(pair))
        invoke(work, ["iverilog", "-g2012", "-s", "ClockTest", "-o", "test", "SampleTop.v",
                      "FastToggle.v", "wrapper.v", library, HERE/"clock.sv"])
        lines = invoke(work, ["vvp", "test"]).decode().splitlines()
        events = verify_events(lines)
        checked = check_sdc(work, pll, pair, sta) if sta else {"status": "not_run"}
        files = [p for p in work.iterdir() if p.suffix in (".v", ".lib", ".sdc", ".tcl")
                 and p.name != "actual.sdc"]
        if keep:
            keep.mkdir()
            for file in files:
                (keep/file.name).write_bytes(file.read_bytes())
        return dict(pair=pair, sdc=constraints(pair).splitlines(), events=events,
                    clock_check=checked, generated={p.name: hash_file(p) for p in files},
                    model=hash_file(library), timing=[digest(r) for r in reports])
