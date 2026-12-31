"""Exercise post-map functional evidence with and without live RAM pin substitutions."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from xumi_tools.project.manifest import digest
from ..stage39b.shared import prepare
from ..stage52mapping.__main__ import portable_digests
from . import CELLS, HERE, LINKS, MODEL, PACKAGE, ROOT, altered, cycles, inputs, require

TOOLS = [sys.executable, "-m", "xumi_tools"]


def run(work, *argv, code=0, error=None):
    proc = subprocess.run(argv, cwd=work, capture_output=True, text=True, timeout=180,
                          env=dict(os.environ, PYTHONPATH=str(ROOT), PYTHONNOUSERSITE="1"))
    require(proc.returncode == code, (argv, proc.returncode, proc.stderr[-640:], proc.stdout[-480:]))
    if error:
        require(not proc.stdout and error in proc.stderr, proc.stderr)
        return proc.stderr.strip()
    return proc.stdout


def baseline(work, exe):
    prepare(work, 256, manual=True)
    info = inputs(work)
    receipts = dict(contract=digest(work / "contract.json"), vectors=digest(work / "events.jsonl"))
    argv = [exe, "Ram.xum", "--image", "DATA=data.hex", "--events", "events.jsonl", "--batch-size", "67"]
    trace = run(work, *argv).splitlines()
    summary = json.loads(trace.pop())
    require(summary == dict(engine="interpreter", status="ok", events=info["events"],
                            checked=info["events"]-1), summary)
    require(len(trace) == info["events"] and json.loads(trace[0])["after"] == dict(q=None, delayed=None),
            "expected an unknown Xumi output before first synchronous reset")

    run(work, exe, "--extension", PACKAGE, "--emit", "extension-lock", "-o", "lock.json")
    files = json.loads((work / "lock.json").read_text())["packages"]["ice40.ram"]["files"]
    host = [*TOOLS, "extensions", "--extension", PACKAGE, "--locked", "lock.json", "--run"]
    cmd = [*host, "ice40.ram:map", "--", "Ram.xum", "--compiler", exe, "--image", "DATA=data.hex",
           "--out", "mapped"]
    mapped = json.loads(run(work, *cmd))
    require(mapped == json.loads(run(work, *cmd, "--check")), "mapping changed on rebuild")
    require(mapped["cells"] == CELLS and mapped["functional_replay"] == "not_run", "unexpected mapping")
    artifacts = portable_digests(work / "mapped", mapped)
    ref = json.loads((HERE.parent / "stage52mapping/results.json").read_bytes())["cases"]["ram-hard"]
    require(artifacts == ref["artifacts"], "different mapping from the pinned 52m deployment")
    receipts["netlist"] = mapped["artifacts"]["mapped.json"]
    (work / "receipt.json").write_text(json.dumps(receipts, sort_keys=True) + "\n")
    info.update(artifacts=artifacts, files=files, interpreter=summary,
                inputs={k: digest(work / k) for k in ("data.hex", "Ram.xum", "contract.json", "events.jsonl")})
    return info, host


def integrated(work, exe, host, model):
    # Request a second mapping plus replay. Check publication and independent
    # verification of its result against the receipt for the first build.
    args = [*host, "ice40.ram:map", "--", "Ram.xum", "--compiler", exe, "--image", "DATA=data.hex",
            "--replay", "contract.json", "--model-root", model.parent]
    cmd = [*args, "--vectors", "events.jsonl", "--receipt", "receipt.json", "--out", "verified"]
    report = json.loads(run(work, *cmd))
    delivery = work / "verified"
    require(report == json.loads(run(work, *cmd, "--check")), "changed verified delivery")
    require(report["functional_replay"] == "passed" and report["timing"] == "not_run",
            "wrong verification claim")
    require(digest(delivery / "mapped.json") == digest(work / "mapped/mapped.json") and
            digest(delivery / "replay.json") == report["artifacts"]["replay.json"],
            "replay report or mapped artifact differs")
    raw = (work / "events.jsonl").read_text().splitlines(keepends=True)
    second = json.loads(raw[1])
    second["expect"]["delayed"] = 1
    raw[1] = json.dumps(second) + "\n"
    (work / "wrong.jsonl").write_text("".join(raw))
    error = run(work, *args, "--vectors", "wrong.jsonl", "--out", "rejected",
                code=1, error="E_MAPPING")
    require("replay failed" in error and "delayed" in error and not (work / "rejected").exists(),
            "unexpected publication or wrong failure")
    return {key: report["replay"][key] for key in ("binding", "checked", "events", "pins")}


def independent(work, model):
    # Use the old, two-point Verilog bench. It reads the seven non-clock
    # inputs from a separate stream and never parses a replay report.
    run(work, "yosys", "-qp", "read_json net.json; check -assert Ram; write_verilog -noattr mapped.v")
    run(work, "iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "tb", "-o", "sim",
        model, "mapped.v", "../bench.sv")
    shutil.copyfile(work.parent / "stimulus.txt", work / "stimulus.txt")
    trace = run(work, "vvp", "sim")
    (work / "two-point.log").write_text(trace)
    lines = iter(trace.splitlines())
    errors = 0
    first = None
    for step, (_, _, old, new) in enumerate(cycles(), 1):
        for phase, golden in (("P", old), ("S", new)):
            if golden is None:
                continue
            number, when, q, delayed = next(lines).split()
            require((int(number), when) == (step, phase), "unexpected two-point observation")
            bits = dict(q=q, delayed=delayed)
            bad = [p for p in bits if bits[p] != f"{golden[p]:016b}"]
            if bad:
                # Every post-edge value must persist at the falling edge.
                errors += 2 if phase == "S" else 1
                if first is None:
                    p = bad[0]
                    first = dict(event=3*step-(2 if phase == "P" else 1), port=p,
                                 expected=f"{golden[p]:016b}", actual=bits[p])
    require(list(lines) == [f"END {step}"], "missing two-point samples")
    return first, errors


def trial(work, host, model, fault):
    folder = work / fault
    folder.mkdir()
    src = work / "mapped/mapped.json"
    path = folder / "net.json"
    if fault == "normal":
        shutil.copyfile(src, path)
    else:
        changed = altered(json.loads(src.read_bytes()), fault)
        path.write_text(json.dumps(changed))
    inspected = json.loads(run(work, *host, "ice40.ram:inspect", "--", path,
                               "--top", "Ram", "--image", "data.hex"))
    require(inspected["known_bits"] == 4096 and inspected["image_checked"]
            and inspected["functional_replay"] == "not_run", "unexpected RAM image audit")
    first, count = independent(folder, model)
    require(bool(first) == (fault != "normal"), "expected a live fault")
    cmd = [*TOOLS, "replay", "contract.json", "--netlist", path, "--vectors", "events.jsonl",
           "--model-root", model.parent]
    bound = [*cmd, "--receipt", "receipt.json"]
    if fault != "normal":
        # A wrong delivery should already fail before simulation. Remove the
        # receipt explicitly for a separate test of the actual bad wiring.
        detail = run(work, *bound, code=2, error="E_REPLAY")
        require("receipt does not match artifacts" in detail, detail)
    result = json.loads(run(work, *(cmd if first else bound), code=int(bool(first))))
    require(result["binding"] == ("unchecked" if first else "checked")
            and result["timing"] == "not_run" and result["inputs"]["netlist"] == digest(path),
            "wrong coverage claim")
    (folder / "replay.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    require(result["status"] == result["functional_replay"] == ("failed" if first else "passed"),
            "wrong functional status")
    require(result["events"] == 28638 and result["checked"] == 28637 and
            result["clocks"] == dict(clk=dict(edge="rising", checked=9546)), "incomplete event sampling")
    require(result["first"] == first and result["mismatches"] == count, (first, count, result))
    wrong = LINKS[3:5] if fault == "RADDR" else []
    require(result["pins"] == dict(checked=len(LINKS), mismatches=wrong,
                                  status="failed" if wrong else "passed"), result["pins"])
    return dict(status=result["status"], first=first, mismatches=count, pins=result["pins"],
                binding=result["binding"], clocks=result["clocks"],
                image_bits=inspected["known_bits"], trace=digest(folder / "two-point.log"))


def incomplete(work, model):
    cmd = [*TOOLS, "replay", "contract.json", "--netlist", "mapped/mapped.json"]
    empty = work / "empty"
    empty.mkdir()
    vectors = (work / "events.jsonl").read_text().splitlines(keepends=True)
    (work / "truncated.jsonl").write_text("".join(vectors[:-1]))
    row = json.loads(vectors[1])
    row["inputs"]["re"] ^= 1
    vectors[1] = json.dumps(row) + "\n"
    (work / "edge.jsonl").write_text("".join(vectors))
    row["inputs"]["re"] ^= 1
    del row["expect"]["delayed"]
    vectors[1] = json.dumps(row) + "\n"
    (work / "partial.jsonl").write_text("".join(vectors))
    failures = {}
    for source, root, expected in [
        ("truncated.jsonl", model.parent, "expected 28638 events, got 28637"),
        ("edge.jsonl", model.parent, "event 2: data changed on active edge: clk"),
        ("partial.jsonl", model.parent, "event 2: incomplete or unexpected outputs"),
        ("events.jsonl", empty, "cells_sim.v"),
    ]:
        detail = run(work, *cmd, "--model-root", root, "--vectors", source, code=2, error="E_REPLAY")
        require(expected in detail, detail)
        failures[source] = expected
    return failures


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--model", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    model = args.model.resolve(strict=True)
    require(model.name == "cells_sim.v" and digest(model) == MODEL, "expected the fixed HX1K model")
    exe = args.compiler.resolve(strict=True)
    work = args.out.resolve()
    work.mkdir(parents=True)
    tools = {k: digest(Path(shutil.which(k))) for k in ("yosys", "iverilog", "vvp")}
    compiler = digest(exe)
    report, host = baseline(work, exe)
    report.update(model=MODEL, rejected=incomplete(work, model), compiler=compiler,
                  verified=integrated(work, exe, host, model), tools=tools)
    with ThreadPoolExecutor(max_workers=4) as pool:
        names = ("normal", "MASK", "WADDR", "RADDR")
        jobs = {k: pool.submit(trial, work, host, model, k) for k in names}
        report["cases"] = {k: job.result() for k, job in jobs.items()}
    require(json.loads((work / "normal/replay.json").read_bytes()) ==
            json.loads((work / "verified/replay.json").read_bytes()), "different CLI and integrated replay")
    require(digest(exe) == compiler and digest(model) == MODEL and
            all(digest(Path(shutil.which(k))) == v for k, v in tools.items()), "tools changed during replay")
    (work / "results.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.compare:
        known = json.loads((HERE / "results.json").read_bytes())
        require(report == dict(known, compiler=report["compiler"]), "changed RAM results")
    print(json.dumps(report["cases"], indent=2))


if __name__ == "__main__":
    main()
