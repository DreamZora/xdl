"""OpenSTA comparison for the characterized register cones of routed CCGM1A1 designs."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from .links import require


def read(path):
    return json.loads(path.read_bytes())


def scalar(key, ps):
    return f'{key} (scalar) {{ values ("{ps / 1000:.6f}"); }}'


def transfer(pin, ps, clock=False):
    sense = "non_unate" if clock or pin.startswith("I") else "positive_unate"
    kind = "rising_edge" if clock else "combinational"
    return f'''timing () {{
        related_pin : "{pin}"; timing_type : {kind}; timing_sense : {sense};
        {scalar("cell_rise", ps)} {scalar("cell_fall", ps)}
        {scalar("rise_transition", 1)} {scalar("fall_transition", 1)}
    }}'''


def buffer(model, ps):
    return f'''cell ({model}) {{
        pin (A) {{ direction : input; }}
        pin (Y) {{ direction : output; function : "A"; {transfer("A", ps)} }}
    }}'''


def register(i, table, side):
    checks = []
    for key in ("setup", "hold"):
        ps = table[key]["D"]
        checks.append(f'''timing () {{
            related_pin : "CLK"; timing_type : {key}_rising;
            {scalar("rise_constraint", ps)} {scalar("fall_constraint", ps)}
        }}''')
    return f'''cell (F{i}) {{
        ff (IQ, IQN) {{ clocked_on : "CLK"; next_state : "D"; }}
        pin (CLK) {{ direction : input; clock : true; }}
        pin (D) {{ direction : input; {" ".join(checks)} }}
        pin (Q) {{ direction : output; function : "IQ";
            {transfer("CLK", table["tcq"]["Q"][side], clock=True)}
        }}
    }}'''


def lookup(i, cell, table, side):
    # Build the Boolean function from the same delivered LUT truth bits;
    # never infer an arc from which path was reported critical.
    inputs = [f"I{k}" for k in range(len(cell["inputs"]))]
    require(inputs and set(inputs) == cell["inputs"].keys(), ("unexpected LUT", i))
    terms = []
    for index in range(1 << len(inputs)):
        if cell["params"][index]:
            literals = [name if index & (1 << k) else "!" + name for k, name in enumerate(inputs)]
            terms.append("(" + " & ".join(literals) + ")")
    ports = "".join(f"pin ({pin}) {{ direction : input; }}" for pin in inputs)
    timing = "".join(transfer(pin, table["comb"][pin]["O"][side]) for pin in inputs)
    return f'''cell (L{i}) {{
        {ports}
        pin (Y) {{ direction : output; function : "{" | ".join(terms)}"; {timing} }}
    }}'''


def liberty(design, view, side):
    # This file is an STA projection, not a synthesizable replacement.
    models = [f'''library (corner_{side}) {{
        delay_model : table_lookup; time_unit : "1ns"; capacitive_load_unit (1,pf);
        input_threshold_pct_rise : 50; input_threshold_pct_fall : 50;
        output_threshold_pct_rise : 50; output_threshold_pct_fall : 50;
        slew_lower_threshold_pct_rise : 20; slew_upper_threshold_pct_rise : 80;
        slew_lower_threshold_pct_fall : 20; slew_upper_threshold_pct_fall : 80;''']
    for i, (cell, table) in enumerate(zip(design, view["cells"], strict=True)):
        if cell["kind"] == "clock":
            models.append(buffer("ClockBuffer", table["comb"]["PAD"]["O"][side]))
        elif cell["kind"] == "dff":
            models.append(register(i, table, side))
        elif cell["kind"] == "lut" and cell["inputs"]:
            models.append(lookup(i, cell, table, side))
    for i, route in enumerate(view["routes"]):
        if route["ps"] is not None and design[route["to"]]["kind"] in ("lut", "dff"):
            models.append(buffer(f"B{i}", route["ps"][side]))
    return "\n".join([*models, "}"])


def netlist(design, view):
    # Keep all dynamic launchers, not just the previously selected worst row.
    # Unknown RAM-clock and external I/O cones terminate at free input ports.
    free = set()
    wires = set()
    instances = []
    sinks = {}
    for i, route in enumerate(view["routes"]):
        target, source = route["to"], route["from"]
        if design[target]["kind"] not in ("lut", "dff"):
            continue
        origin = design[source]
        driven = origin["kind"] in ("clock", "dff") or (
            origin["kind"] == "lut" and origin["inputs"])
        if route["ps"] is None or not driven:
            node = f"open{i}"
            free.add(node)
        else:
            node = f"p{i}"
            wires.add(node)
            instances.append(f"B{i} line{i} (.A(n{source}),.Y({node}));")
        sinks[target, route["to_pin"]] = node
    for i, cell in enumerate(design):
        node = f"n{i}"
        kind = cell["kind"]
        if kind == "clock":
            instances.append(f"ClockBuffer src (.A(clk),.Y({node}));")
        elif kind == "dff":
            require(sinks[i, "CLK"] in wires, ("missing register clock", i))
            instances.append(f'F{i} ff{i} (.CLK({sinks[i,"CLK"]}),.D({sinks[i,"D"]}),.Q({node}));')
        elif kind == "lut" and cell["inputs"]:
            pins = ",".join(f".{pin}({sinks[i,pin]})" for pin in cell["inputs"])
            instances.append(f"L{i} lut{i} ({pins},.Y({node}));")
        else:
            continue
        wires.add(node)
    ports = ",".join(["clk", *sorted(free)])
    module = [f"module routed({ports});", f"input {ports};", f"wire {','.join(sorted(wires))};",
              *instances, "endmodule"]
    return "\n".join(module) + "\n"


def script(launchers, endpoints, period_ns):
    starts = " ".join(f"ff{i}/Q" for i in launchers)
    stops = " ".join(f"ff{i}/D" for i in endpoints)
    return f'''read_liberty -max late.lib
read_liberty -min early.lib
read_verilog routed.v
link_design routed
set_operating_conditions -analysis_type on_chip_variation
set sta_crpr_enabled 0
create_clock -name clk -period {period_ns} [get_ports clk]
set_propagated_clock [get_clocks clk]
set starts [get_pins {{{starts}}}]
if {{[llength $starts] != {len(launchers)}}} {{error "missing launch pins"}}
foreach sink {{{stops}}} {{
    foreach mode {{max min}} {{
        set result [find_timing_paths -from $starts -to [get_pins $sink] -path_delay $mode]
        if {{[llength $result] != 1}} {{error "expected one critical path at $sink $mode"}}
        set p [lindex $result 0]
        set source [get_full_name [get_property $p startpoint]]
        set stop [get_full_name [get_property $p endpoint]]
        puts "SAMPLE $source $stop $mode [$p data_arrival_time] [$p data_required_time] [$p slack]"
        report_checks -from $starts -to [get_pins $sink] -path_delay $mode -digits 6 -no_line_splits
    }}
}}
puts COMPLETE
'''


def run(work, starts, expected, period):
    (work / "check.tcl").write_text(script(starts, sorted(expected), period))
    proc = subprocess.run(["sta", "-no_init", "-no_splash", "-exit", "check.tcl"], cwd=work,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)
    text = proc.stdout
    require(proc.returncode == 0 and "COMPLETE" in text and "Error:" not in text, text[-3000:])
    rows = {}
    for line in text.splitlines():
        if not line.startswith("SAMPLE "):
            continue
        _, start, end, mode, arrival, required, slack = line.split()
        src = int(re.fullmatch(r"ff(\d+)/Q", start)[1])
        dst = int(re.fullmatch(r"ff(\d+)/D", end)[1])
        kind = {"max": "setup", "min": "hold"}[mode]
        value = float(slack) * 1e12
        reference = expected[dst][kind + "_ps"] - ((100 - period) * 1000 if mode == "max" else 0)
        require((dst, kind) not in rows and src in starts and abs(value - reference) <= .1,
                (start, end, mode, value, reference, text[-2500:]))
        rows[dst, kind] = dict(check=kind, launch=src, capture=dst, expected_ps=reference,
                              arrival_ps=float(arrival) * 1e12, required_ps=float(required) * 1e12,
                              measured_ps=value)
    require(len(rows) == 2 * len(expected), ("missing timing checks", text[-1000:]))
    return list(rows.values())


def compare(root, record, corner):
    delivery = root / record["case"] / str(record["seed"])
    report = read(delivery / "report.json")
    require(all(report[k] == record[k] for k in ("image_sha256", "layout_sha256", "circuit_sha256")),
            "mixed timing inputs")
    design = read(delivery / "circuit.json")["cells"]
    view = record["corners"][corner]
    starts = [i for i, cell in enumerate(design) if cell["kind"] == "dff"]
    expected = {r["to"]: r for r in view["internal"]
                if r["setup_ps"] is not None and r["hold_ps"] is not None}
    require(expected and (record["case"] != "pulse_count" or len(expected) == 4), "incomplete table")
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "early.lib").write_text(liberty(design, view, 0))
        (work / "late.lib").write_text(liberty(design, view, 1))
        (work / "routed.v").write_text(netlist(design, view))
        measured = run(work, starts, expected, 100)
        stressed = run(work, starts, expected, 1)
        if record["case"] == "pulse_count":
            require(any(r["check"] == "setup" and r["measured_ps"] < 0 for r in stressed),
                    "stress period did not expose negative setup")
        require(run(work, starts, expected, 100) == measured, "recovery changed timing")
    return dict(case=record["case"], seed=record["seed"], corner=corner,
                image_sha256=record["image_sha256"], layout_sha256=record["layout_sha256"],
                measured=measured, stressed=stressed, restored=True,
                incomplete_endpoints=sum(row["missing_setup"] or row["missing_hold"]
                                         for row in view["internal"]))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("coverage", type=Path)
    parser.add_argument("out", type=new_report)
    args = parser.parse_args()
    model = read(args.coverage)
    require(model["revision"] == os.environ["GITHUB_SHA"] and model["family"] == "gatemate",
            "unexpected coverage revision")
    version = subprocess.check_output(["sta", "-version"], text=True).strip()
    rows = [compare(args.root, run, corner) for run in model["runs"] for corner in run["corners"]]
    require(len(rows) == 12, "incomplete corner inventory")
    report = dict(revision=model["revision"], version=version, runs=rows, signoff="not_verified")
    save_report(args.out, json.dumps(report, indent=2) + "\n")
    print(version, "OpenSTA endpoint checks", sum(len(r["measured"]) for r in rows))


if __name__ == "__main__":
    main()
