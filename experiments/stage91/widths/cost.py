"""Cross-check parameterized library costs and unknown inputs against frozen 1.0.1 sources."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.narrow_fix.levels import masks, patterns, reference
from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import bench, call, fingerprint, require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ARCHIVE = HERE / "cost.json"
FORMATS = {"sv": "read_verilog -sv", "v": "read_verilog", "rtlil": "read_rtlil", "gates": "read_rtlil"}


def specializations():
    for w in (*range(1, 18), 65):
        yield "XStored", {"W": w}, "std" if w <= 16 else "trial"
    for w, e in ((8, 3), (16, 3), (8, 8), (1, 1), (1, 7), (3, 6), (8, 65)):
        old = "std" if (w, e) in ((8, 3), (16, 3)) else "trial" if e <= w else None
        yield "XExtend", {"W": w, "E": e}, old
    for w, n in ((1, 1), (2, 1), (4, 1), (4, 4), (3, 2), (4, 2),
                 (9, 8), (10, 8), (13, 8), (26, 8), (27, 8), (129, 128)):
        old = "std" if (w, n) in ((9, 8), (13, 8)) else "trial" if 2 <= n < w else None
        yield "XNarrow", {"W": w, "N": n}, old


def stored(w):
    """Observe the cold slot, reset, partially unknown payload, stall, replace and drain."""
    a = ("x10" * w)[:w]
    b = ("01x" * w)[:w]
    empty = "0" * w
    cold = "x" * w
    full, data = "x", cold
    for rst, valid, word, ready in (
        ("1", "0", cold, "0"), ("0", "1", a, "0"), ("0", "1", b, "0"),
        ("0", "1", b, "1"), ("0", "0", cold, "1"), ("0", "1", cold, "0"),
        ("1", "1", a, "1"),
    ):
        for clk in "01":
            if clk == "1":
                if rst == "1":
                    full, data = "0", empty
                elif full == "0" or ready == "1":
                    full = valid
                    if valid == "1":
                        data = word
            allowed = "1" if ready == "1" else {"0": "1", "1": "0", "x": "x"}[full]
            yield (dict(clk=clk, rst=rst, valid_in=valid, data_in=word, ready_out=ready),
                   dict(ready_in=allowed, valid_out=full, data_out=data))


def narrow(word, n):
    if len(word) == n:
        return dict(low_bits=word, saturated=word, clipped="0")
    out = reference(word, n)
    if n == 1:
        # The single output bit represents -1 for every negative input and 0 otherwise.
        out["saturated"] = word[0]
    return out


def vectors(top, params):
    w = params["W"]
    if top == "XStored":
        return list(stored(w))
    if top == "XNarrow":
        return [(dict(data_in=word), narrow(word, params["N"])) for word in patterns(w)]
    # Keep the extension contract at 0, 1 and X, as in stage 80.
    e = params["E"]
    words = dict.fromkeys(word.replace("z", "x") for word in patterns(w))
    return [(dict(data_in=word), dict(zero_ext="0"*e + word, sign_ext=word[0]*e + word))
            for word in words]


def run_xumi(work, *args, notice):
    result = subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=60)
    require(result.returncode == 0, (args, result.stderr[:800]))
    lines = result.stderr.splitlines()
    require(len(lines) == int(notice) and all(": NOTICE N_UNVERIFIED_PARAMS:" in line for line in lines),
            (args, result.stderr[:800]))
    return result.stdout


def interpreter(work, exe, top, parameters, outputs, rows, notice):
    """Drive unknowns from a never-written RAM. External Z is folded into X here."""
    w = parameters["W"]
    extra = ", in valid_in: bit, in ready_out: bit" if top == "XStored" else ""
    ports = ", ".join(f"out {pin}: {'bit' if pin in ('clipped','ready_in','valid_out') else f'uint[{width}]'}"
                      for pin, width in outputs.items())
    params = ", ".join(f"{k} = {v}" for k, v in parameters.items())
    pins = "clk = clk, rst = rst, valid_in = valid_in, ready_out = ready_out, " if extra else ""
    drives = "\n".join(f"        drive {pin} = unit.{pin}" for pin in outputs)
    (work / "Probe.xum").write_text(f"""module Probe(
    in clk: clock, in rst: bit, in store: bit, in payload: uint[{w}], in holes: uint[{w}]{extra},
    out observed: uint[{w}], {ports}
) {{
    sync rising(clk) reset high(rst) {{
        ram scratch: uint[{w}] depth 1
        port untouched = read_now(scratch, 0)
        let mixed = payload | (untouched & holes)
        inst unit = {top}[{params}]({pins}data_in = mixed)
        write scratch(0, payload, store)
        drive observed = mixed
{drives}
    }}
}}
""")
    with (work / "events.jsonl").open("w") as stream:
        for ins, _ in rows:
            data = masks(ins["data_in"])
            values = dict(clk=0, rst=0, store=0, payload=data["value"], holes=(1 << w)-1-data["known"])
            values.update({k: int(v) for k, v in ins.items() if k != "data_in"})
            stream.write(json.dumps(dict(inputs=values))+"\n")
    stream = run_xumi(work, exe, "Probe.xum", "--lib", top+".xum", "--events", "events.jsonl",
                     "--known-bits", "--batch-size", "64", notice=notice)
    trace = stream.splitlines()
    require(json.loads(trace.pop()) == dict(events=len(rows), status="ok", checked=0,
                                            engine="interpreter"), top)
    for i, ((ins, values), line) in enumerate(zip(rows, trace, strict=True), 1):
        expected = {k: masks(word) for k, word in values.items()}
        expected["observed"] = masks(ins["data_in"])
        row = json.loads(line)
        require(row["event"] == i and row["after"] == expected, (i, ins, expected, row))


def hardware(work, exe, top, params, rows, notice):
    inputs, outputs = [{k: len(value) for k, value in side.items()} for side in rows[0]]
    interpreter(work, exe, top, params, outputs, rows, notice)
    (work / "rows.txt").write_text("".join("".join(a.values())+"\n" for a, _ in rows))
    (work / "bench.v").write_text(bench(inputs, outputs, top, len(rows)))
    flags = [item for k, v in params.items() for item in ("-P", f"{k}={v}")]
    costs = {}
    for fmt, reader in FORMATS.items():
        dut = "dut." + fmt
        text = run_xumi(work, exe, top+".xum", *flags, "--emit", fmt, notice=notice)
        (work / dut).write_text(text)
        call(work, "yosys", "-q", "-p",
             f"{reader} {dut}; hierarchy -check -top {top}; proc; check -assert; "
             "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
             "write_json cells.json; write_verilog -noattr mapped.v")
        mapped = json.loads((work / "cells.json").read_bytes())["modules"][top]
        check_ports(mapped, inputs, outputs)
        costs[fmt] = logic(mapped)
        for source in (dut if fmt in ("sv", "v") else "raw.v", "mapped.v"):
            dialect = "-g2012" if source.endswith(".sv") else "-g2005"
            call(work, "iverilog", dialect, "-s", "bench", "-o", "sim", source, "bench.v")
            trace = call(work, "vvp", "sim").splitlines()
            for (ins, expected), line in zip(rows, trace, strict=True):
                require(line.split() == list(expected.values()), (fmt, source, ins, expected, line))
    return costs


def source(top, location):
    # "current" identifies the original width expansion in the archived report.
    revision = "ad0f7a13" if location == "current" else "refs/tags/legacy_v1.0.1"
    folder = "experiments/stdlib/trial" if location == "trial" else "stdlib/std"
    return subprocess.check_output(["git", "show", f"{revision}:{folder}/{top}.xdl"], cwd=ROOT)


def read_cost(work, compiler, top, params, rows, location, notice):
    (work / (top + ".xum")).write_bytes(source(top, location))
    costs = hardware(work, compiler, top, params, rows, notice)
    require(all(cost == costs["sv"] for cost in costs.values()), (top, params, costs))
    return costs["sv"]


def check(compiler, baseline):
    released = json.loads((ROOT / "experiments/patch_release/build.json").read_bytes())
    previous = sha256(baseline.read_bytes()).hexdigest()
    require(previous == released["package"]["compiler"], "expected published 1.0.1 baseline")
    tools = dict(baseline=previous, candidate=sha256(compiler.read_bytes()).hexdigest(),
                 yosys=call(ROOT, "yosys", "-V").strip(),
                 iverilog=subprocess.check_output(["iverilog", "-V"], text=True,
                                                   stderr=subprocess.PIPE).splitlines()[0].strip())
    records = {}
    for top, params, old in specializations():
        rows = vectors(top, params)
        with TemporaryDirectory() as folder:
            work = Path(folder)
            cost = read_cost(work, compiler, top, params, rows, "current", old != "std")
            if old is not None:
                prior = read_cost(work, baseline, top, params, rows, old, False)
                require(prior == cost, ("cost drift", top, params, prior, cost))
            if top == "XStored":
                require(cost["flops"] == params["W"]+1 and cost["ready_depth"] == 1, cost)
            elif top == "XExtend" or params["W"] == params["N"]:
                require(not any(cost.values()), ("expected wiring", top, params, cost))
            else:
                require(not cost["flops"], ("unexpected state", top, params, cost))
        key = top + "".join(f"_{k}{v}" for k, v in params.items())
        records[key] = dict(levels=len(rows), reference=old, oracle=fingerprint(rows), cost=cost)
    require(tools["candidate"] == sha256(compiler.read_bytes()).hexdigest(), "candidate changed during run")
    files = {f"{top}/{location}": sha256(source(top, location)).hexdigest()
             for top in ("XStored", "XExtend", "XNarrow") for location in ("std", "trial", "current")}
    return dict(tools=tools, files=files, formats=list(FORMATS), records=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, default=ROOT / "target/v101/revised/published-download/kit/xdl")
    parser.add_argument("--print", action="store_true", help="write fresh results to stdout")
    args = parser.parse_args()
    report = check(args.compiler.resolve(strict=True), args.baseline.resolve(strict=True))
    if args.print:
        print(json.dumps(report, indent=2, sort_keys=True))
        return
    expected = json.loads(ARCHIVE.read_bytes())
    for section in ("formats", "files", "records"):
        require(report[section] == expected[section], f"{section} changed")
    rows = list(report["records"].values())
    reference = sum(row["reference"] is not None for row in rows)
    print(f"{len(rows)} parameter sets, {reference} paired, {sum(r['levels'] for r in rows)} events. "
          "Interpreter and four outputs before/after synthesis passed.")
    if expected["tools"] != report["tools"]:
        print("Tool identities differ from the archive.", report["tools"])


if __name__ == "__main__":
    main()
