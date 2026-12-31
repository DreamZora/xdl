"""Exercise a signed sensor stream with reset, clear, per-sample faults and stalls."""
import argparse
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, simulate
from experiments.stage107.__main__ import expected, write_rows

HERE = Path(__file__).resolve().parent
TOP = "telemetry"


def samples(width, reorder=False):
    # Generate physical words from independent signed quantities, not by decoding
    # the candidate's packed output. The scoreboard retains only valid samples.
    span = 1 << width
    half = span // 2
    latest = (0, 0, 0)
    valid = [0, 0]

    def watch(limit):
        sensor, value, fault = latest
        return dict(source_id=sensor, reading=value % span, alarm=int(fault or value < limit),
                    last_good=valid[-1] % span, previous=valid[-2] % span)

    def tick(sensor, value, fault, limit, *, rst=0, clear=0, capture=1):
        nonlocal latest
        raw = (sensor * span + value % span) * 2 + fault
        if reorder:
            raw = (fault * span + value % span) * 4 + sensor
        req = dict(rst=rst, clear=clear, capture=capture, raw=raw, minimum=limit % span)
        row = dict(inputs=req, before=watch(limit))
        if rst or clear:
            valid[:] = [0, 0]
            latest = (0, 0, 0)
        elif capture:
            latest = (sensor, value, fault)
            if not fault:
                valid.append(value)
        return dict(row, expect=watch(limit))

    reset = tick(3, -half, 1, 0, rst=1)
    del reset["before"]
    yield reset
    yield tick(1, -half, 0, 0)
    yield tick(2, half - 1, 0, half - 1)
    yield tick(3, 0, 1, -half)
    yield tick(2, -half, 0, 0, capture=0)
    yield tick(3, -half, 1, 0, clear=1)
    values = range(-half, half) if width <= 5 else [-half, -half + 1, -1, 0, 1, half - 1]
    for sensor, value, bad in product(range(4), values, range(2)):
        yield tick(sensor, value, bad, value)
        yield tick(sensor, value, bad, half - 1, capture=0)
        yield tick(sensor, value, bad, -half)
    yield tick(3, -half, 1, 0, rst=1)


def hardware(work, width, rows, artifacts):
    inputs = dict(clk=1, rst=1, clear=1, capture=1, raw=width+3, minimum=width)
    outputs = dict(source_id=2, reading=width, alarm=1, last_good=width, previous=width)
    (work / "bench.v").write_text(testbench(inputs, outputs, TOP, rows))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    checks = [(i, phase, pack(row[phase], outputs)) for i, row in enumerate(rows, 1)
              for phase in ("before", "expect") if phase in row]
    costs = {}
    for fmt, reader in FORMATS.items():
        source = "dut." + fmt
        (work / source).write_text(artifacts[fmt])
        call(work, "yosys", "-qp", f"{reader} {source}; hierarchy -check -top {TOP}; proc; "
             "check -assert; write_verilog -noattr raw.v; synth -flatten -noabc; "
             "scc -expect 0; check -assert; write_json net.json; write_verilog -noattr net.v")
        module = json.loads((work / "net.json").read_text())["modules"][TOP]
        check_ports(module, inputs, outputs)
        costs[fmt] = logic(module)
        for dut in (source if fmt in ("sv", "v") else "raw.v", "net.v"):
            for got, (i, phase, want) in zip(simulate(work, dut, TOP), checks, strict=True):
                require(got.split() == want, (TOP, fmt, dut, i, phase, want, got))
    return dict(observations=len(checks), costs=costs)


def migrate(work, run, req, design, width, variant):
    # The producer relocates the fault bit to the top; outputs retain their meaning.
    rows = list(samples(width, reorder=True))
    write_rows(work, rows, "reordered.jsonl")
    updated = design.replace("sensor: uint[2], value: sint[W], fault: bit",
                             "fault: bit, value: sint[W], sensor: uint[2]")
    request = dict(req, sim="reordered.jsonl")
    name = "/project/telemetry.xum"
    if variant != TOP:
        stale = dict(request, overlays={name: updated})
        rejected = json.loads(run("--session-v1", data=(json.dumps(stale) + "\n").encode(), status=1))
        diag = rejected["diagnostic"]
        require(diag["code"] == "E_MISMATCH" and diag["event"]["index"] == 2, diag)
        updated = updated.replace("slice(raw, W + 2, W + 1)", "slice(raw, 1, 0)")
        updated = updated.replace("slice(raw, W, 1)", "slice(raw, W + 1, 2)")
        updated = updated.replace("bit_at(raw, 0)", "bit_at(raw, W + 2)")
    changed = dict(request, overlays={name: updated})
    messages = "".join(json.dumps(r) + "\n" for r in (req, changed, req))
    base, modified, restored = map(json.loads, run("--session-v1", data=messages.encode()).splitlines())
    cold = json.loads(run("--session-v1", data=(json.dumps(changed) + "\n").encode()))
    for k in ("artifacts", "trace"):
        require(modified[k] == cold[k] and base[k] == restored[k], k)
    require(modified["trace"] == expected(rows), "reordered sample")
    return hardware(work, width, rows, modified["artifacts"])


def variants():
    # Change just one rule between neighboring runs, keeping the datapath intact.
    design = (HERE / "manual.xum").read_text()
    yield "manual", design
    design = design.replace("Sample(sensor = 0, value = 0, fault = 0)", "Sample.zero")
    yield "record_zero", design
    design = design.replace("Pair(0)", "Pair.zero")
    yield "array_zero", design
    yield "telemetry", (HERE / "telemetry.xum").read_text()


def replay(work, compiler, width, variant, design):
    (work / "telemetry.xum").write_text(design)
    rows = list(samples(width))
    write_rows(work, rows, "samples.jsonl")
    req = dict(version=1, top="telemetry.xum", params=dict(W=width),
               emit=[*FORMATS, "signature", "ir"], sim="samples.jsonl")
    path = "/project/telemetry.xum"
    edits = [(design.replace("clear ? Pair.zero" if "Pair.zero" in design else "clear ? Pair(0)",
                             "clear ? history"), "E_MISMATCH")]
    if variant == TOP:
        edits.extend([(design.replace("Sample, raw", "Sample, as_sint(raw)"), "E_TYPE"),
                      (design.replace("Sample, raw", "Sample, slice(raw, W + 1, 0)"), "E_TYPE")])
    commands = [req, req, *(dict(req, overlays={path: text}) for text, _ in edits), req]
    stream = "".join(json.dumps(msg) + "\n" for msg in commands)
    run = isolated_run(work, compiler)
    cold, hot, *errors, fixed = map(json.loads, run("--session-v1", data=stream.encode(), status=1).splitlines())
    for result in (cold, hot, fixed):
        require(result["ok"], result.get("diagnostic"))
        require(result["trace"] == expected(rows), (width, variant, "trace"))
        require(result["artifacts"] == cold["artifacts"], (width, variant, "artifact"))
    require(hot["plan_reused"] and not hot["rebuilt"], "cold cache")
    reject = []
    for (text, code), broken in zip(edits, errors, strict=True):
        diag = broken["diagnostic"]
        require(not broken["ok"] and diag["code"] == code, diag)
        if code == "E_MISMATCH":
            ev = diag["event"]
            require((ev["index"], ev["phase"]) == (6, "after"), ev)
            reject.append([code, ev["index"], ev["signal"]])
        else:
            line = diag["primary"]["line"]
            require("unpack(" in text.splitlines()[line-1], diag)
            reject.append([code, line, diag["primary"]["column"]])
    checks = hardware(work, width, rows, cold["artifacts"])
    if width == 5:
        checks["migration"] = migrate(work, run, req, design, width, variant)
    return dict(samples=len(rows), **checks, rejected=reject)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    results = {}
    for width in (1, 5, 65):
        pair = {}
        for variant, design in variants():
            with TemporaryDirectory() as folder:
                pair[variant] = replay(Path(folder), exe, width, variant, design)
            require(pair["manual"]["costs"] == pair[variant]["costs"], (width, pair))
            if width == 5:
                require(pair["manual"]["migration"] == pair[variant]["migration"], "migration costs")
        results[width] = pair
    print(json.dumps(results, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
