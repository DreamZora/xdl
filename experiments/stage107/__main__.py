"""Compare three ways of maintaining the payload at the same clock and port boundary."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage92.mask.clients import pack, testbench
from experiments.stage92.mask.replay import FORMATS, gate_cost, simulate
from experiments.stage96.runner import EMIT, session
from . import clients, mixed
from .bind import bind
from .edits import edits, exercise

HERE = Path(__file__).parent
TYPES = {"sample": ("Sample", 4), "labels": ("Labels", 2), "opcode": ("Opcode", 2),
         "u2": ("uint[2]", 2)}


def source(leaf, replace=None):
    name, suffix = leaf.split("_")
    body = (HERE / "templates" / f"{name}.xum.in").read_text()
    if replace:
        require(replace[0] in body, replace)
        body = body.replace(*replace)
    return bind(body, TYPES[suffix][0])


def project(top, leaves, method):
    main = (HERE / "clients" / f"{top}.xum").read_text()
    files = {}
    for leaf in leaves:
        if method == "explicit":
            t, width = TYPES[leaf.split("_")[1]]
            main = main.replace(f"$packed_width({t})", str(width))
        text = source(leaf) if method == "bound" else (HERE / "plain" / f"{leaf}.xum").read_text()
        files[f"{leaf}.xum"] = text
    return {f"{top}.xum": main, **files}


def write_rows(work, rows, filename):
    (work / filename).write_text("".join(json.dumps(r) + "\n" for r in rows))


def expected(rows):
    trace = [dict(sample=i, before=r.get("before"), after=r["expect"])
             for i, r in enumerate(rows, 1)]
    trace.append(dict(checked=len(rows), engine="interpreter", samples=len(rows), status="ok"))
    return trace


def check_types(artifacts, top, leaves):
    ir = artifacts["ir"]["definitions"]
    paths = artifacts["netmap"]["paths"]
    require(set(ir) == {top, *leaves}, list(ir))
    for leaf in leaves:
        name, suffix = leaf.split("_")
        actual, width = TYPES[suffix]
        signals = ir[leaf]["signals"]
        group = ("a", "b", "chosen") if name == "choose" else ("data_in", "front", "rear", "data_out")
        for pin in group:
            signal = signals[pin]
            layout = signal.get("layout")
            require(signal["width"] == width, signal)
            require(layout is None if suffix == "u2" else layout["name"] == actual, signal)
        require(list(paths.values()).count(leaf) == (2 if top == "dispatch" else 1), paths)
    return paths


def hardware(work, exe, top, req, inputs, outputs, rows):
    args = [exe, req["top"], "--no-source-comments"]
    for filename in req["libs"]:
        args.extend(["--lib", filename])
    (work / "rows.txt").write_text("".join("".join(pack(r["inputs"], inputs))+"\n" for r in rows))
    (work / "bench.v").write_text(testbench(inputs, outputs, top, rows))
    observations = [pack(r[p], outputs) for r in rows for p in ("before", "expect") if p in r]
    costs, exports = {}, {}
    for fmt in FORMATS:
        costs[fmt], files = gate_cost(work, args, top, fmt, inputs, outputs)
        ports = json.loads((work / "generic.json").read_text())["modules"][top]["ports"]
        require(list(ports) == [*inputs, *outputs], ports)
        exports[fmt] = (work / f"dut.{fmt}").read_bytes()
        for filename in files:
            actual = simulate(work, filename, top)
            for i, (want, got) in enumerate(zip(observations, actual, strict=True), 1):
                require(got.split() == want, (top, fmt, filename, i, got, want))
    return dict(steps=len(rows), observations=len(observations), costs=costs), exports


def run(work, exe, top, leaves, method, inputs, outputs, rows):
    files = project(top, leaves, method)
    for file, contents in files.items():
        (work / file).write_text(contents)
    write_rows(work, rows, "sim.jsonl")
    root, *libs = files
    req = dict(version=1, top=root, libs=libs, emit=EMIT, sim="sim.jsonl")
    first, hot = session(work, exe, [req, req])
    require(first["ok"], first.get("diagnostic"))
    require(hot["ok"] and not hot["rebuilt"] and hot["plan_reused"], top)
    require(first["artifacts"] == hot["artifacts"] and first["trace"] == hot["trace"] == expected(rows), top)
    paths = check_types(first["artifacts"], top, leaves)
    report, exports = hardware(work, exe, top, req, inputs, outputs, rows)
    report.update(paths=paths, reused=hot["reused"])
    mutations = exercise(work, exe, req, list(edits(files, source, method)))
    return report, exports, mutations


def widen(work, exe, method):
    files = project("sensor", ["choose_sample"], method)
    for file, contents in files.items():
        (work / file).write_text(contents)
    rows = list(clients.sensor(5))
    write_rows(work, list(clients.sensor()), "sim.jsonl")
    write_rows(work, rows, "wide.jsonl")
    base = dict(version=1, top="sensor.xum", libs=["choose_sample.xum"], emit=EMIT, sim="sim.jsonl")
    wider = {str(work / name): text.replace("uint[3]", "uint[4]") for name, text in files.items()}
    if method == "bound":
        wider[str(work / "choose_sample.xum")] = source("choose_sample", ("uint[3]", "uint[4]"))
    change = dict(base, overlays=wider, sim="wide.jsonl")
    report = {}
    if method == "explicit":
        rejected, = session(work, exe, [change])
        diag = rejected["diagnostic"]
        require(diag["code"] == "E_TYPE" and "Uint(5)" in diag["message"], diag)
        report["stale_width"] = diag
        top = str(work / "sensor.xum")
        wider[top] = wider[top].replace("out reading: uint[4]", "out reading: uint[5]")
    original, hot, undo = session(work, exe, [base, change, base])
    cold, = session(work, exe, [change])
    require(hot["ok"] and hot["trace"] == expected(rows), hot.get("diagnostic"))
    for left, right in ((hot, cold), (original, undo)):
        require(left["artifacts"] == right["artifacts"] and left["trace"] == right["trace"], method)
    require(hot["artifacts"]["signature"]["outputs"]["reading"]["width"] == 5, method)
    for file, text in wider.items():
        Path(file).write_text(text)
    cost, exports = hardware(work, exe, "sensor", base,
                             dict(primary=5, spare=5, prefer_spare=1),
                             dict(reading=5, usable=1, level=4), rows)
    return dict(report, **cost, rebuilt=hot["rebuilt"]), exports


def traffic(rows, lane):
    accepted = delivered = cancelled = replaced = reserved = 0
    for row in rows[1:]:
        pins, before = row["inputs"], row["before"]
        count = before["count_" + lane]
        if pins["rst"]:
            cancelled += count
            continue
        push = pins["valid_" + lane] and before["ready_" + lane]
        pop = pins["take_" + lane] and before["pending_" + lane]
        accepted += push
        delivered += pop
        replaced += push and pop and count == 2
        reserved += before["error_" + lane]
    require(accepted == delivered + cancelled and replaced and reserved, lane)
    return dict(accepted=accepted, delivered=delivered, cancelled=cancelled,
                full_replace=replaced, invalid_code=reserved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    results = {}
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for top, leaf, inputs, outputs, rows in clients.cases():
            report = results[top] = {}
            if top == "dispatch":
                report["traffic"] = {lane: traffic(rows, lane) for lane in "ab"}
            for method in ("explicit", "query", "bound"):
                trial, exports, mutations = run(work, exe, top, [leaf], method, inputs, outputs, rows)
                if method == "explicit":
                    control = exports
                    report["faults"] = mutations
                require(control == exports, (top, method, "hardware changed"))
                require(mutations == report["faults"], (top, method, "diagnostics changed"))
                report[method] = trial
        leaves = [f"{name}_{suffix}" for name in ("choose", "buffer")
                  for suffix in ("labels", "opcode", "u2")]
        trial, _, mutations = run(work, exe, "mixed", leaves, "bound",
                                   mixed.INPUTS, mixed.OUTPUTS, list(mixed.vectors()))
        results["mixed"] = dict(trial, edits=mutations)
        wide = results["wider"] = {}
        for method in ("explicit", "query", "bound"):
            wide[method], exports = widen(work, exe, method)
            if method == "explicit":
                control = exports
            require(control == exports, (method, "wider hardware changed"))
    print(json.dumps(results, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
