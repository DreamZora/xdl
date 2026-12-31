"""Check infix/rounded constant division in serial timing and memory layout."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage13.hardware import logic
from experiments.stage7a.runner import check_ports
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, simulate
from . import bank, uart


def command(work, exe, top, files, params):
    for path, text in files.items():
        (work / path).write_text(text)
    entry = top + ".xum"
    args = [exe, entry]
    for path in files:
        if path != entry:
            args.extend(["--lib", path])
    for name, n in params.items():
        args.extend(["-P", f"{name}={n}"])
    return args


def expected(work, case):
    top, inputs, outputs, rows = (case[k] for k in ("top", "inputs", "outputs", "rows"))
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    (work / "sim.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
    return [pack(row[phase], outputs) for row in rows for phase in ("before", "expect") if phase in row]


def first_diff(values, actual, outputs):
    require(len(values) == len(actual), (len(values), len(actual)))
    for step, (want, got) in enumerate(zip(values, actual)):
        if want != got:
            for pin, w, g in zip(outputs, want, got, strict=True):
                if w != g:
                    require("x" not in g and "z" not in g, got)
                    return dict(sample=(step + 1)//2 + 1, phase="before" if step % 2 else "after",
                                signal=pin, expected=int(w, 2), actual=int(g, 2))


def trace(work, cmd, rows, fault):
    if fault:
        result = subprocess.run([*cmd, "--sim", "sim.jsonl"], capture_output=True, text=True, cwd=work,
                                timeout=30)
        pattern = r"E_MISMATCH: sample (\d+) phase=(before|after) signal=(\w+) expected=(\d+) actual=(\d+)"
        m = re.search(pattern, result.stderr)
        require(result.returncode == 1 and m and len(result.stdout.splitlines()) == int(m[1])-1,
                result.stderr)
        return dict(sample=int(m[1]), phase=m[2], signal=m[3], expected=int(m[4]), actual=int(m[5]))
    raw = call(work, *cmd, "--sim", "sim.jsonl")
    observed = list(map(json.loads, raw.splitlines()))
    require(observed.pop() == dict(engine="interpreter", checked=len(rows), samples=len(rows),
                                   status="ok"), cmd)
    for i, (row, got) in enumerate(zip(rows, observed, strict=True), 1):
        require(got == dict(sample=i, before=row.get("before"), after=row["expect"]), (i, got, row))


def evaluate(work, case, cmd, values, *, fault=False):
    """Compare pre/post each edge; require known injected faults on every path."""
    witness = case["witness"] if fault else None
    actual = trace(work, cmd, case["rows"], fault)
    require(actual == witness, (case["name"], witness, actual))
    top = case["top"]
    emitted = {}
    costs = {}
    for fmt, reader in FORMATS.items():
        path = "dut." + fmt
        emitted[fmt] = call(work, *cmd, "--emit", fmt, "--no-source-comments")
        (work / path).write_text(emitted[fmt])
        call(work, "yosys", "-qp", f"{reader} {path}; hierarchy -check -top {top}; proc; check -assert; "
             "select -assert-none t:$div t:$divfloor t:$mod t:$modfloor; write_verilog -noattr raw.v; "
             "synth -flatten -noabc; check -assert; scc -expect 0; write_json net.json; "
             "write_verilog -noattr mapped.v")
        design = json.loads((work / "net.json").read_bytes())["modules"][top]
        check_ports(design, case["inputs"], case["outputs"])
        costs[fmt] = logic(design)
        for design_file in (path if fmt in ("v", "sv") else "raw.v", "mapped.v"):
            rows = [s.split() for s in simulate(work, design_file, top)]
            diff = first_diff(values, rows, case["outputs"])
            require(diff == witness, (case["name"], fmt, design_file, witness, diff))
    if not fault:
        (work / "map.json").write_text(call(work, *cmd, "--no-source-comments", "--emit", "netmap"))
        flags = [item for fmt in FORMATS for item in (f"--verify-{fmt}", f"dut.{fmt}")]
        status = json.loads(call(work, *cmd, "--no-source-comments", "--verify-map", "map.json", *flags))
        require(set(status["verified"]) == {"map", *FORMATS}, status)
    return emitted, costs, witness


def exercise(work, case, old, exe, mutate):
    pins = expected(work, case)
    top = case["top"]
    args = command(work, old, top, case["baseline"], case["baseline_params"])
    original, costs, _ = evaluate(work, case, args, pins)
    # The new compiler must still accept the unmodified design.
    trace(work, [exe, *args[1:]], case["rows"], False)
    for fmt in FORMATS:
        preserved = call(work, exe, *args[1:], "--emit", fmt, "--no-source-comments")
        require(original[fmt] == preserved, (case["name"], fmt, "legacy output changed"))
    args = command(work, exe, top, case["candidate"], case["params"])
    migrated, new_costs, _ = evaluate(work, case, args, pins)
    require(migrated == original and new_costs == costs, case["name"])
    args = command(work, exe, top, mutate(case), case["params"])
    _, _, mismatch = evaluate(work, case, args, pins, fault=True)
    return dict(cycles=len(case["rows"]), checks=len(pins), costs=costs, fault=mismatch)


def diagnostics(work, exe):
    explicit, candidate = bank.sources()
    results = {}
    for name, files, params, error, token in [
        ("partial-frame", uart.candidate("exact"), dict(CLK_HZ=13), "E_DIV", "/"),
        ("zero-frame", uart.candidate("floor"), dict(CLK_HZ=3), "E_CONSTRAINT", "where"),
        ("incomplete-byte", candidate, dict(W=31), "E_DIV", "/"),
        ("empty-page", candidate, dict(N=0), "E_PARAM", "N"),
        ("missing-tail", explicit, dict(ROWS=2), "E_CONSTRAINT", "where"),
        ("extra-tail", explicit, dict(ROWS=4), "E_CONSTRAINT", "where"),
    ]:
        top, *deps = files
        for file, text in files.items():
            (work / file).write_text(text)
        request = dict(version=1, top=top, libs=deps, params=params)
        result = subprocess.run([exe, "--session-v1"], input=json.dumps(request)+"\n",
                                cwd=work, text=True, capture_output=True, timeout=30)
        require(result.returncode == 1 and not result.stderr, result)
        diag = json.loads(result.stdout)["diagnostic"]
        location = diag["primary"]
        text = files[top].splitlines()[location["line"]-1]
        require(location["file"] == top and diag["code"] == error and
                text[location["column"]-1:location["end_column"]-1] == token, diag)
        results[name] = dict(code=error, primary=location, message=diag["message"])
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path, help="pre-migration xumi")
    p.add_argument("compiler", type=Path, help="candidate xumi")
    args = p.parse_args()
    old, exe = args.baseline.resolve(strict=True), args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        results = dict(cases={}, diagnostics=diagnostics(work, exe))
        for workload in (uart, bank):
            for case in workload.cases():
                results["cases"][case["name"]] = exercise(work, case, old, exe, workload.fault)
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
