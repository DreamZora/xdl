"""Replay plain Xumi using the independent stage 59 arithmetic history."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil

from experiments.legacy_release import ROOT as V1
from ..stage52.fixtures import copy_source
from xumi_tools.coverage import require
from ..stage7d.measure import digest
from ..stage53db.__main__ import FLAGS, MODEL
from ..stage53db.library import PARAMS, TIMING, parameters, pinned, read
from ..stage59dsp import external
from ..stage59dsp.replay import BENCH, simulate, unpack, vectors
from ..syntax.verify_rtl import run, ToolFailure

HERE = Path(__file__).resolve().parent
SOURCE = V1 / "examples/stage59/Product.xdl"
ROWS = 65567


def events(rows):
    for i, row in enumerate(rows):
        flags, a, b = int(row[0]), int(row[1:3], 16), int(row[3:5], 16)
        before, after = int(row[5:9], 16), int(row[9:13], 16)
        rst = flags & 1
        yield (0, rst, a, b, before if i else None)
        yield (1, rst, a, b, after)
        if flags & 2:
            yield (1, 1, a, b, after)
        yield (0, int(flags != 0), a, b, after)
        if flags & 2:
            yield (0, 0, a, b, after)


def interpret(work, cmd, rows):
    with (work / "events.jsonl").open("w") as out:
        for clk, rst, a, b, result in events(rows):
            trial = dict(inputs=dict(clk=clk, rst=int(rst), a=a, b=b))
            if result is not None:
                trial["expect"] = dict(result=result)
            print(json.dumps(trial), file=out)
    trace = run(work, *cmd, "--events", "events.jsonl", "--known-bits", "--batch-size", "256",
                timeout=120).splitlines()
    summary = json.loads(trace.pop())
    require(summary == dict(engine="interpreter", status="ok", checked=3*ROWS+1, events=3*ROWS+2),
            "interpreter did not check the whole trace")
    for i, (line, event) in enumerate(zip(trace, events(rows), strict=True), 1):
        expected = event[-1]
        sample = json.loads(line)
        result = sample["after"]["result"]
        require(sample["event"] == i and result["known"] == (65535 if i > 1 else 0)
                and (i == 1 or result["value"] == expected), f"event {i}: {line}")
    return summary


def probes(work, cmd, stages, signed):
    events = [dict(inputs=dict(clk=clk, rst=int(i == 0), a=2, b=5)) for i in range(6) for clk in (0, 1)]
    (work / "cold.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    trace = run(work, *cmd, "--events", "cold.jsonl", "--known-bits").splitlines()
    require(len(trace) == 13, "cold event count")
    rising = []
    for line in trace[1:-1:2]:
        result = json.loads(line)["after"]["result"]
        require(result["known"] in (0, 65535), "partly known cold output")
        rising.append(f"{result['value']:04x}" if result["known"] else "xxxx")
    require(rising == ["0000"] + ["xxxx"]*stages + ["0000"] + ["000a"]*(4-stages),
            "single cold reset did not reveal uninitialized stages")

    # Force a bug in source. The old product at the first stage must survive a running reset.
    bad = SOURCE.read_text().replace("next first = product", "next first = rst ? 0 : product")
    (work / "fault.xum").write_text(bad)
    with (work / "events.jsonl").open() as samples:
        (work / "prefix.jsonl").write_text("".join(next(samples) for _ in range(90)))
    try:
        run(work, cmd[0], "fault.xum", *cmd[2:], "--events", "prefix.jsonl", "--known-bits")
    except ToolFailure as exc:
        match = re.search(r"E_MISMATCH: event (\d+) signal=result expected=(\d+) actual=0 ", str(exc))
        require(match and tuple(map(int, match.groups())) == (40+3*stages, 64833 if signed else 8769),
                f"unexpected reset fault: {exc}")
        return rising, match[0].strip()
    raise ValueError("missed middle-stage reset")


def check_rtl(work, name, rtl, cold):
    exe = name + ".vvp"
    run(work, "iverilog", "-g2012" if name == "sv" else "-g2005", "-s", "bench",
        f"-Pbench.ROWS={ROWS}", "-o", exe, rtl, BENCH)
    out = run(work, "vvp", exe, timeout=120)
    require(out == f"PASS {ROWS} {3*ROWS+1}\n", f"{work}/{name}: {out[:200]}")
    run(work, "iverilog", "-g2012" if name == "sv" else "-g2005", "-s", "cold",
        "-o", "cold.vvp", rtl, HERE / "cold.v")
    startup = run(work, "vvp", "cold.vvp").splitlines()
    require(startup == cold, f"{name}: cold reset mismatch {startup}")
    return dict(rtl=digest(work/rtl), observations=3*ROWS+1, cold=startup)


def physical(work, patched, model, signed, stages, codes, data):
    # Use the distribution's multiplier map without the optional ice40_dsp packing pass.
    run(work, "yosys", "-qp", "read_rtlil rtlil.il; "
        "synth_ice40 -device u -top Product -run begin:coarse; "
        "techmap -map +/mul2dsp.v -map +/ice40/dsp_map.v "
        "-D DSP_A_MAXWIDTH=16 -D DSP_B_MAXWIDTH=16 -D DSP_A_MINWIDTH=2 "
        "-D DSP_B_MINWIDTH=2 -D DSP_Y_MINWIDTH=11 -D DSP_NAME=$__MUL16X16; "
        "synth_ice40 -device u -top Product -run coarse:; "
        "check -assert; write_json net.json")
    return check_device(work, patched, model, signed, stages, codes, data)


def check_device(work, patched, model, signed, stages, codes, data):
    """Check a delivered mapping without rewriting it before routing."""
    mapped = json.loads((work / "net.json").read_bytes())["modules"]["Product"]
    before = simulate(work, model, mapped, False, ROWS)
    require(before["cells"] == dict(SB_DFFSR=32, SB_DFF=16*stages, SB_MAC16=1), "unexpected mapping")
    log = run(work, patched, *FLAGS, "--json", "net.json", timeout=90)
    (work / "route.log").write_text(log)
    route = json.loads((work / "routed.json").read_bytes())
    top = route["modules"]["top"]
    key = "SB_MAC16_MUL_" + ("S" if signed else "U") + "_16X16_BYPASS"
    timing = external.check(work, parameters(codes[key]), data[key], stages)
    unpack(top, mapped, signed, False)
    (work / "adapted.json").write_text(json.dumps(route, sort_keys=True))
    after = simulate(work, model, top, True, ROWS)
    hashes = {file: digest(work / file) for file in ("test.asc", "timing.sdf", "checks.json")}
    return dict(mapped=before, routed=after, timing=timing, hashes=hashes, mode=key)


def exercise(root, compiler, patched, model, codes, data, mode, stages):
    signed = mode == 2
    work = root / f"m{mode}s{stages}" / "dut"
    work.mkdir(parents=True)
    rows = list(vectors(signed, stages))
    require(len(rows) == ROWS, "incomplete stimulus")
    vector_file = work.parent / "vectors.hex"
    vector_file.write_text("".join(rows))
    top = copy_source(SOURCE, work)
    cmd = [compiler, top.name, "-P", f"MODE={mode}", "-P", f"STAGES={stages}"]
    trace = interpret(work, cmd, rows)
    cold, fault = probes(work, cmd, stages, signed)
    exports = {}
    for name in ("rtlil", "sv", "v", "gates"):
        direct = name in ("rtlil", "gates")
        file = name + ".il" if direct else "dut." + name
        (work / file).write_text(run(work, *cmd, "--emit", name))
        rtl = name + ".v" if direct else file
        if direct:
            run(work, "yosys", "-qp", f"read_rtlil {file}; check -assert; write_verilog -noattr {rtl}")
        exports[name] = check_rtl(work, name, rtl, cold)
        exports[name]["export"] = digest(work / file)
    device = physical(work, patched, model, signed, stages, codes, data)
    return dict(mode=mode, cold=cold, fault=fault, stages=stages, edges=ROWS, vectors=digest(vector_file),
                interpreter=trace, exports=exports, device=device)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "icestorm", "patched", "out"):
        cli.add_argument("--" + name, type=Path, required=True)
    cli.add_argument("--jobs", type=int, default=4)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    root = args.out.resolve()
    root.mkdir(parents=True)
    compiler, patched, ice = (p.resolve(strict=True) for p in (args.compiler, args.patched, args.icestorm))
    model = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve() / "share/yosys/ice40/cells_sim.v"
    pinned(model, MODEL)
    codes, data = read(ice)
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "iverilog", "vvp")}
    tools.update(patched=digest(patched), compiler=digest(compiler), model=MODEL, modes=PARAMS, timings=TIMING)
    rejected = []
    input_file = copy_source(SOURCE, root)
    for bad in ("STAGES=1", "STAGES=4", "MODE=3"):
        try:
            run(root, compiler, input_file, "-P", bad, "--emit", "rtlil")
        except ToolFailure as exc:
            require("E_CONSTRAINT" in str(exc), f"unexpected parameter diagnostic: {exc}")
            rejected.append(bad)
        else:
            raise ValueError(f"accepted {bad}")
    with ThreadPoolExecutor(args.jobs) as pool:
        tasks = [pool.submit(exercise, root, compiler, patched, model, codes, data, mode, stages)
                 for mode in (1, 2) for stages in (2, 3)]
        cases = [task.result() for task in tasks]
    report = dict(cases=cases, tools=tools, source=digest(SOURCE), rejected=rejected,
                  bench=digest(BENCH), cold_bench=digest(HERE / "cold.v"))
    (root / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.compare:
        expected = json.loads((HERE / "results.json").read_bytes())
        for tool in ("compiler", "patched"):
            expected["tools"][tool] = tools[tool]
        require(expected == report, "source replay changed")
    for case in cases:
        check = case["device"]["timing"]
        print(case["mode"], case["stages"], check["data_setup"], check["slack_ps"], "ps")


if __name__ == "__main__":
    main()
