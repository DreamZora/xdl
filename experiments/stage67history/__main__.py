"""Exercise the actual six-bit link with an independent, non-readable effect counter."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from xumi_tools.project.manifest import digest
from ..syntax.verify_rtl import run
from . import (CLOCKS, HERE, INPUTS, NUMBERS, OUTPUTS, SOURCE, STATE,
               account, check_prefix, compare, trials, witness)


def bench(work, inputs):
    ports = ", ".join(f".{p}({p})" for p in INPUTS + OUTPUTS)
    states = ", ".join("dut."+p for p in STATE)
    # The ledger resets at the start of a trial only. It has no path back to the DUT.
    (work/"bench.v").write_text(f"""module tb;
    reg start, {', '.join(INPUTS)};
    wire ready, pending;
    Toggle dut({ports});
    integer i, accepted, effects;
    reg [6:0] stimulus [0:{len(inputs)-1}];
    always @(posedge tx_clk)
        if (!tx_rst && offer && ready) accepted <= accepted+1;
    always @(posedge rx_clk)
        if (!rx_rst && take && pending) effects <= effects+1;
    initial begin
        $readmemb("events.bin", stimulus);
        for (i=0; i<{len(inputs)}; i=i+1) begin
            {{start, {', '.join(INPUTS)}}} = stimulus[i];
            if (start) begin
                accepted=0;
                effects=0;
            end
            #1;
            $display("%b %b %0d %0d", {{ready, pending}}, {{{states}}}, accepted, effects);
        end
    end
endmodule
""")
    (work/"events.bin").write_text("".join(str(int(start))+"".join(str(row[p]) for p in INPUTS)+"\n"
                                         for start, row in inputs))


def interpret(work, compiler, inputs):
    (work/"events.jsonl").write_text("".join(json.dumps(dict(inputs=row))+"\n" for _, row in inputs))
    trace = run(work, compiler, SOURCE.name, "--events", "events.jsonl", "--batch-size", "31")
    (work/"trace.jsonl").write_text(trace)
    lines = trace.splitlines()
    require(json.loads(lines.pop()) == dict(status="ok", checked=0, events=len(inputs), engine="interpreter"),
            "incomplete interpreter trace")
    pins = []
    for index, line in enumerate(lines, 1):
        row = json.loads(line)
        require(row["event"] == index and row["after"].keys() == set(OUTPUTS), "bad interpreter event")
        pins.append("".join("x" if row["after"][p] is None else str(row["after"][p]) for p in OUTPUTS))
    require(len(pins) == len(inputs), "missing interpreter samples")
    return pins


def inventory(net):
    """Only the named Q bits may store information. Reject unknown state and clocks."""
    module = net["modules"]["Toggle"]
    require(not module.get("memories") and not module.get("processes"), "hidden memory or process")
    wires = module["netnames"]
    expected = {tuple(wires[name]["bits"]): wires[domain+"_clk"]["bits"]
                for name, domain in zip(STATE, CLOCKS, strict=True)}
    require(len(expected) == len(STATE) and all(len(q) == 1 for q in expected), "aliased state")
    combinational = {"$_AND_", "$_NOT_", "$_XOR_", "$_XNOR_"}
    for cell in module["cells"].values():
        kind = cell["type"]
        if kind not in combinational:
            require(kind in {"$_SDFF_PP0_", "$_SDFFE_PP0P_"}, f"unexpected cell {kind}")
            pins = cell["connections"]
            require(expected.pop(tuple(pins["Q"]), None) == pins["C"], "wrong Q or clock")
    require(not expected, "missing state")


def hardware(work, compiler, fmt):
    source = fmt+".src"
    run(work, compiler, SOURCE.name, "--emit", fmt, "-o", source)
    dialect = "-g2012" if fmt == "sv" else "-g2001"
    if fmt in ("v", "sv"):
        raw = source
        load = f"read_verilog {'-sv' if fmt == 'sv' else ''} {source}; proc"
    else:
        raw = fmt+".raw.v"
        load = f"read_rtlil {source}; write_verilog -noattr {raw}"
    net, synth = fmt+".json", fmt+".synth.v"
    run(work, "yosys", "-qp", f"{load}; hierarchy -check -top Toggle; check -assert; "
        f"synth -top Toggle; check -assert; scc -expect 0; write_json {net}; write_verilog -noattr {synth}")
    inventory(json.loads((work/net).read_bytes()))
    outputs = []
    for file in (raw, synth):
        run(work, "iverilog", dialect, "-s", "tb", "-o", "bench", file, "bench.v")
        trace = run(work, "vvp", "bench")
        (work/(file+".log")).write_text(trace)
        outputs.append(trace)
    require(outputs[0] == outputs[1], f"synthesis changed {fmt}")
    return outputs[0], dict(source=digest(work/source), synth=digest(work/synth))


def check(work, compiler):
    work.mkdir(parents=True)
    shutil.copyfile(SOURCE, work/SOURCE.name)
    suite = list(trials())
    inputs = [(i == 0, row) for trial in suite for i, row in enumerate(trial.events())]
    bench(work, inputs)
    pins = interpret(work, compiler, inputs)
    trace, files = None, {}
    for fmt in ("v", "sv", "rtlil", "gates"):
        samples, files[fmt] = hardware(work, compiler, fmt)
        require(trace is None or trace == samples, f"state mismatch {fmt}")
        trace = samples
    data = []
    for index, (line, levels) in enumerate(zip(trace.splitlines(), pins, strict=True), 1):
        observed, state, accepted, effects = line.split()
        require(observed == levels, f"interpreter mismatch at {index}")
        data.append((observed, state, int(accepted), int(effects)))
    offset, probes, pairs = 0, {}, {}
    for trial in suite:
        rows = list(trial.events())
        segment = data[offset:offset+len(rows)]
        expected = list(account(rows, pins[offset:offset+len(rows)]))
        require([row[2:] for row in segment] == expected, f"wrong ledger for {trial}")
        offset += len(rows)
        side = witness(trial, segment)
        if not trial.delivered:
            first, prior = side, segment
            continue
        check_prefix(trial, prior, segment, side[0])
        pair = compare(first, side, trial.sampled)
        if trial.probe is not None:
            key = str(trial.number)
            probes.setdefault(key, []).append((trial.probe, side[-1][1][:2]))
        else:
            key = ("sampled" if trial.sampled else "stopped")+str(trial.number)
            pairs[key] = pair
    require(offset == len(data) and len(pairs) == 2*len(NUMBERS), "missing trial")
    require(probes.keys() == {"1", "2"} and all(len({p[0] for p in rows}) == 64 for rows in probes.values()),
            "missing probe")
    (work/"probes.json").write_text(json.dumps(probes, indent=2)+"\n")
    return dict(pairs=pairs, events=offset, trials=len(suite), probes_per_state=64,
                next_states={key: len({state[1] for _, state in rows}) for key, rows in probes.items()},
                files=files, state_order=STATE, source=digest(SOURCE), events_sha256=digest(work/"events.bin"),
                probes_sha256=digest(work/"probes.json"), trace_sha256=sha256(trace.encode()).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    report = check(args.out, args.compiler.resolve(strict=True))
    output = json.dumps(report, sort_keys=True, indent=2)+"\n"
    (args.out/"results.json").write_text(output)
    if args.compare:
        require(output == (HERE/"results.json").read_text(), "changed history proof")
    print(f"67a: {report['trials']} trials, {report['events']} events, "
          f"{report['probes_per_state']} probes per recovery state")


if __name__ == "__main__":
    main()
