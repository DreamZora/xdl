"""Run the same multi-cycle probes on the interpreter, RTL and synthesized netlists."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from ..stage54bind import require, run
from ..stage54bind.trials import bind, digest
from ..stage55eda.__main__ import native, check_binding
from . import CASES, DEPTH, EXAMPLE, FAULTS, HERE, logical, predict, stimulus
from .fixtures import mutate
from .hardware import check


def events(top, command, stimulus_text, expected):
    raw = native(command, "--events", "-", "--batch-size", "7", inputs=stimulus_text)
    rows = list(map(json.loads, raw.splitlines()))
    summary = rows.pop()
    require(summary == dict(checked=len(expected), events=len(expected), status="ok", engine="interpreter"),
            summary)
    require(rows == [dict(event=i, after=logical(top, value)) for i, value in enumerate(expected, 1)],
            f"{top}: Xumi events changed")


def trial(compiler, work, top, fault):
    local = copytree(EXAMPLE / "local", work / "local")
    source = EXAMPLE / (top + ".xum")
    args = [compiler, source, "--extension", local]
    lock = work / "pipeline.lock"
    lock.write_text(native(args, "--emit", "extension-lock"))
    command = [*args, "--extension-lock", lock]
    selected = [*command, "--device", "lab"]
    model = mutate(local, top, fault)
    if fault:
        run(*selected, "--emit", "binding", error="E_LOCK")
        lock.write_text(native(args, "--emit", "extension-lock"))

    vectors = list(stimulus(top))
    expected = list(predict(top, vectors))
    physical = list(predict(top, vectors, fault))
    misses = [i for i, (a, b) in enumerate(zip(expected, physical, strict=True), 1) if a != b]
    require(bool(misses) == (fault not in ("", "rerouted")), (top, fault))
    stimulus_text = "".join(json.dumps(dict(inputs=v, expect=logical(top, w))) + "\n"
                            for v, w in zip(vectors, expected, strict=True))
    (work / "events.jsonl").write_text(stimulus_text)
    events(top, command, stimulus_text, expected)
    events(top, selected, stimulus_text, expected)
    raw = native(selected, "--emit", "binding")
    (work / "binding.json").write_text(raw)
    report = json.loads(raw)
    require(report["lock"] == json.loads(lock.read_bytes()), "wrong package lock")
    require(set(report["instances"]) == {top + ".pipe"}, "missing physical instance")
    clock = report["instances"][top + ".pipe"]["clock"]
    require(clock["root_port"] == "clk" and
            (clock.get("status") == "unconstrained") == (top == "Falling"), clock)

    if misses:
        error = bind(compiler, source, work / "rejected", "lab", [local], error="E_SIM")
        require("case=" in error and "actual=" in error, error)
    reference = bind(compiler, source, work / "python", "lab", [local], verify=not misses)
    definition, = reference["definitions"].values()
    if not misses:
        require(definition["verification"] == dict(status="passed", cases=CASES[top]), "bad case count")
    require(definition["latency"] == DEPTH[top] and definition["state_bits"] == DEPTH[top] * 2,
            "wrong state or latency")
    structures = []
    for fmt in ("v", "sv"):
        for name, cmd in (("model", command), ("bound", selected)):
            folder = work / f"{name}-{fmt}"
            folder.mkdir()
            rtl = folder / (name + "." + fmt)
            rtl.write_text(native(cmd, "--emit", fmt))
            if fmt == "v":
                require(rtl.read_bytes() == (work / "python" / rtl.name).read_bytes(),
                        f"{name}: Python and native Verilog diverged")
            if name == "model":
                check(top, rtl, vectors, expected)
            else:
                check_binding(report, reference, rtl)
                structures.append(check(top, rtl, vectors, physical, model, fault))
    require(structures[0] == structures[1], "physical results differ between RTL formats")
    return dict(events=len(vectors), trace=digest(work / "events.jsonl"), source=digest(source),
                package=report["lock"]["packages"]["local.stages"]["files"],
                stale_rejected=bool(fault), wiring=structures[0],
                leaf="E_SIM" if misses else definition["verification"],
                mismatches=len(misses), first=misses[:1])


def exercise(compiler, work):
    tools = dict(compiler=digest(compiler), yosys=run("yosys", "-V").strip(),
                 iverilog=run("iverilog", "-V").splitlines()[0])
    results = {}
    for top, faults in FAULTS.items():
        group = results[top] = {}
        for fault in ("", *faults):
            name = fault or "original"
            row = group[name] = trial(compiler, work / top / name, top, fault)
            print(top, name, row["events"], "events,", row["mismatches"], "differences", flush=True)
    require(tools["compiler"] == digest(compiler), "compiler changed during acceptance")
    return dict(tools=tools, results=results)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, help="a new output directory")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory() as tmp:
        folder = (args.out or Path(tmp) / "results").resolve()
        folder.mkdir(parents=True)
        result = exercise(args.compiler.resolve(strict=True), folder)
        (folder / "results.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
        if args.compare:
            old = json.loads((HERE / "results.json").read_bytes())
            if old["tools"]["compiler"] != result["tools"]["compiler"]:
                print("Different compiler. Comparing all other fields.")
                old["tools"]["compiler"] = result["tools"]["compiler"]
            require(result == old, "58c report changed")
