"""Replay public and held-out flow examples against the candidate or installed root."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage62mul.__main__ import inventory
from experiments.stage78lang.replay import call, compare, require
from experiments.stage91.flow import witness
from experiments.stage91.flow.__main__ import structure
from experiments.stage91.widths.cost import run_xumi
from experiments.stage92.delay import Case, word
from experiments.stage92.delay.__main__ import interpreted, hardware, span
from .hold import circuit, oracle
from .model import cases, QUEUES

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIBRARY = HERE / "lib"
REPORT = ROOT / "docs/measurements/stage-93/flow/verification.json"


def probe(kind):
    if kind in QUEUES:
        template = HERE / "queue.xum.in"
    else:
        template = ROOT / "experiments/stage91/flow/Slot.xum.in"
    return template.read_text().replace("KEY", "flow").replace("COMPONENT", kind)


def events(samples, outputs, cold_ready=None):
    # Include the first cold level; an asserted sink already opens a replacement path.
    cold = {name: "x" * width for name, width in outputs.items()}
    if cold_ready:
        cold[cold_ready] = "1"
    result = []
    for sample in samples:
        for clk, phase in enumerate(("before", "expect")):
            wanted = ({k: word(sample[phase][k], w) for k, w in outputs.items()}
                      if phase in sample else cold)
            result.append((dict(clk=clk, **sample["inputs"]), wanted))
    return result


def matrix():
    for kind, w, d, rows in cases():
        name = f"{kind}-{w}" + (f"-{d}" if d else "")
        args = dict(W=w)
        inputs = dict(clk=1, rst=1, valid_in=1, data_in=w, ready_out=1)
        outputs = dict(ready_in=1, valid_out=1, data_out=w)
        if d:
            args["D"] = d
            outputs["used"] = d.bit_length()
        notice = w > 16 if kind == "stored" else w == 65
        yield kind, rows, Case(name, "Queue" if d else "Slot", probe(kind), inputs, outputs,
                               args, events(rows, outputs), {}, notice)
    for kind in oracle.BUFFERS:
        rows = oracle.workload(kind)
        inputs = dict(clk=1, rst=1, offer=1, ticket=10, pattern=7, permit=1, jam=1)
        outputs = dict(ready=1, waiting=1, head_word=17, advance=1, last_ticket=10,
                       punches=8, position=6)
        queue = kind in QUEUES
        if queue:
            outputs["used"] = 3
        yield kind, rows, Case("tape-" + kind, "tape_punch", circuit.source(kind), inputs,
                               outputs, {}, events(rows, outputs, "ready" if queue else None), {}, queue)


def source_map(work, cmd, root, case, kind):
    data = json.loads(run_xumi(work, *cmd, "--emit", "map", notice=case.notice))
    definitions = data["definitions"]
    inst = "feed" if case.top == "tape_punch" else "slot"
    node = definitions[case.top]["instances"][inst]
    leaf = definitions[node["definition"]]
    expected = case.params or (dict(W=17, D=5) if kind in QUEUES else dict(W=17))
    require(leaf["parameters"] == expected, leaf)
    path = root / "std" / f"{kind}.xum"
    require(leaf["source"] == str(path), leaf)
    actual = node["pins"]["ready_out"]["actual"]
    require(span(case.source.splitlines(), actual) == ("gate" if not case.params else "ready_out"), actual)
    if kind == "fifo":
        storage = leaf["instances"]["storage"]["definition"]
        nested = "fifo_pair" if expected["D"] == 2 else "fifo_ring"
        require(definitions[storage]["source"] == str(root / "std" / f"{nested}.xum"), storage)
    for fmt in ("sv", "v"):
        rtl = run_xumi(work, *cmd, "--emit", fmt, notice=case.notice).splitlines()
        require(span(rtl, node[fmt]) == inst, node)
        for pin, point in node["pins"].items():
            require(span(rtl, point[fmt]) == pin, point)
    return dict(file=path.name, line=actual["line"], instance=inst, params=expected)


def fault(work, cmd, case, source):
    bad = case.source.replace("ready_out = ready_out", "ready_out = valid_in")
    require(bad != case.source, case.name)
    source.write_text(bad)
    job = subprocess.run([*cmd, "--sim", "samples.jsonl"], cwd=work, text=True,
                         capture_output=True, timeout=30)
    match = re.search(r"E_MISMATCH: sample (\d+) phase=\w+ signal=\w+ expected=\d+ actual=\d+", job.stderr)
    require(job.returncode == 1 and match, job.stderr)
    source.write_text(case.source)
    return match.group()


def check(exe, orc, library, item):
    kind, rows, case = item
    lib = ROOT / "stdlib" if kind == "stored" else library
    with TemporaryDirectory() as t:
        work = Path(t)
        source = work / (case.top + ".xum")
        source.write_text(case.source)
        cmd = [exe, source.name, "--library-root", lib]
        for param, value in case.params.items():
            cmd.extend(("-P", f"{param}={value}"))
        meta = source_map(work, cmd, lib, case, kind)
        ir = json.loads(run_xumi(work, *cmd, "--emit", "ir", notice=case.notice))
        inv = inventory(ir)
        ram = [m for module in ir["definitions"].values() for m in module.get("memories", {}).values()]
        memory = [(m["depth"], m["width"], m["read"]["mode"]) for m in ram]
        w, d = meta["params"]["W"], meta["params"].get("D")
        expected = []
        if kind == "sync_fifo" or (kind == "fifo" and d != 2):
            expected = [(d, w, "read_new" if kind == "sync_fifo" else "read_now")]
        require(memory == expected, (case.name, memory))
        result = dict(edges=len(rows), registers=inv["registers"], mapped=meta,
                      memory=[list(m) for m in memory], notice=case.notice)
        (work / "samples.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        sim = [*cmd, "--sim", "samples.jsonl"]
        if case.params and w == 8:
            result["example"] = witness(rows[:11])
            result["fault"] = fault(work, cmd, case, source)
        diff = compare(case.rows, interpreted(work, cmd, case))
        require(not diff, (case.name, diff))
        for name, args in (("interpreter", sim), ("orc", [orc, *sim[1:], "--engine", "orc"])):
            if name == "orc" and memory:
                message = call(work, *args, fails=True)
                require("E_TARGET: LLVM ORC does not support memory cells" in message, message)
                result["orc"] = "E_TARGET: memory"
                continue
            lines = run_xumi(work, *args, notice=case.notice).splitlines()
            expected = [dict(sample=i, before=row.get("before"), after=row["expect"])
                        for i, row in enumerate(rows, 1)]
            expected.append(dict(samples=len(rows), checked=len(rows), engine=name, status="ok"))
            require([json.loads(s) for s in lines] == expected, (case.name, name))
            result[name] = len(rows)
        result["cost"] = hardware(work, cmd, case)
        if case.params:
            paths = structure(json.loads((work / "cells.json").read_text())["modules"][case.top])
            require(paths["ready"] == (kind in (*QUEUES, "stored")) and
                    paths["data"] == paths["valid"] == (kind == "skid"), (case.name, paths))
            result["gates_paths"] = paths
        return case.name, result


def diagnostics(exe, lib):
    errors = {}
    with TemporaryDirectory() as t:
        path = Path(t) / "Queue.xum"
        for kind in ("skid", "cut_ready", "fifo", "sync_fifo"):
            source = probe(kind)
            checks = [("missing", "E_IMPORT", source),
                      ("zero", "E_PARAM", source.replace("W = W", "W = 0")),
                      ("width", "E_TYPE", source.replace("W = W", "W = 9"))]
            if kind in QUEUES:
                checks.append(("depth", "E_PARAM", source.replace("D = D", "D = 0")))
            for fault_name, wanted, text in checks:
                path.write_text(text)
                args = [] if fault_name == "missing" else ["--library-root", lib]
                msg = call(t, exe, path.name, *args, "--emit", "ir", fails=True)
                require(wanted in msg and "NOTICE" not in msg, msg)
                errors[f"{kind}/{fault_name}"] = msg.replace(str(lib), "<library>")
    return errors


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    p.add_argument("--orc", type=Path, default=ROOT / "target/stage92/finalorc/release/xumi")
    p.add_argument("--library-root", type=Path, default=LIBRARY)
    p.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = p.parse_args()
    exe, orc, lib = args.compiler.resolve(), args.orc.resolve(), args.library_root.resolve()
    errors = diagnostics(exe, lib)
    with ThreadPoolExecutor(max_workers=2) as pool:
        observed = dict(pool.map(lambda item: check(exe, orc, lib, item), matrix()))
    report = dict(errors=errors, cases=observed)
    if args.write:
        save_report(args.write, json.dumps(report, sort_keys=True, indent=2) + "\n")
    else:
        require(json.loads(REPORT.read_text()) == report, "changed evidence")
    print(len(observed), "cases", sum(r["edges"] for r in observed.values()), "edges")


if __name__ == "__main__":
    main()
