"""Drive the public replay tool with independent pin and trajectory expectations."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import CASES, EVENTS, EXAMPLE, HERE, LINKS, TOP, build, digest, expected, require, run, vectors


def command(work, view, *, trace=None, netlist=None, model=None):
    args = [sys.executable, "-m", "xumi_tools", "replay", work / (view + ".plan.json"),
            "--netlist", netlist or work / (view + ".json"),
            "--vectors", trace or work.parent / "vectors.jsonl"]
    if view == "leaf":
        args.extend(["--model-root", model or work / "local"])
    return args


def verdict(case, view):
    misses, first = expected(case)
    links = LINKS if view == "leaf" else []
    wrong = links[3:] if case == "rerouted" else links[3:5] if case == "swap" else []
    pins = dict(checked=len(links), mismatches=wrong,
                status="failed" if wrong else "passed" if links else "not_run")
    return dict(status="failed" if misses or wrong else "passed",
                functional_replay="failed" if misses else "passed",
                events=EVENTS, checked=EVENTS, mismatches=misses, first=first, pins=pins,
                clocks=dict(clk=dict(edge="rising", checked=1025)))


def verify(folder, case, view):
    target = verdict(case, view)
    hashes = dict(contract=digest(folder / (view + ".plan.json")), netlist=digest(folder / (view + ".json")),
                  vectors=digest(folder.parent / "vectors.jsonl"))
    receipt = folder / (view + ".receipt.json")
    receipt.write_text(json.dumps(hashes, sort_keys=True) + "\n")
    proc = subprocess.run([*command(folder, view), "--receipt", receipt],
                          capture_output=True, text=True, timeout=90)
    require(proc.returncode == int(target["status"] == "failed"), (case, view, proc.stderr))
    row = json.loads(proc.stdout)
    require(row["binding"] == "checked" and row["inputs"] == hashes and row["warmup"] == 0
            and row["timing"] == "not_run" and row["top"] == TOP, f"scope changed: {case}/{view}")
    checked = {key: row[key] for key in target}
    require(checked == target, (case, view, checked, target))
    (folder / (view + ".report.json")).write_text(proc.stdout)
    return dict(checked, binding=row["binding"], timing=row["timing"],
                netlist=hashes["netlist"], contract=hashes["contract"])


def model_variants(source):
    # The extra output is driven and otherwise unused. The second model
    # keeps every port unchanged but reads a floating internal wire.
    yield ("extra_output",
           source.replace("TAG_Q);", "TAG_Q, extra);", 1).replace("endmodule", "assign extra = 0;\nendmodule"),
           "model interface mismatch: LabTagged")
    yield ("floating_internal",
           source.replace("assign {TAG_Q, Q} = tail;",
                          "wire floating;\n    assign {TAG_Q, Q} = {tail[1], tail[0] ^ floating};"),
           r"LabTagged.\floating is used but has no driver")


def rejected(root):
    """Tamper outside the successful deliveries and keep the original plan intact."""
    def reject(name, args, reason):
        result = subprocess.run(args, capture_output=True, text=True, timeout=60)
        require(result.returncode == 2 and not result.stdout and "E_REPLAY" in result.stderr
                and reason in result.stderr, (name, result.returncode, result.stderr))
        reasons[name] = reason

    reasons = {}
    base = root / "original"
    rows = (root / "vectors.jsonl").read_text().splitlines(keepends=True)
    short = root / "short.jsonl"
    short.write_text("".join(rows[:-1]))
    reject("truncated", command(base, "flat", trace=short), "expected 4100 events, got 4099")
    for key, field, index, reason in (
            ("initial_high", "clk", 0, "initial clock level"),
            ("sampling_race", "d", 1, "data changed on active edge")):
        trial = rows.copy()
        changed = json.loads(trial[index])
        changed["inputs"][field] ^= 1
        trial[index] = json.dumps(changed) + "\n"
        path = root / (key + ".jsonl")
        path.write_text("".join(trial))
        reject(key, command(base, "flat", trace=path), reason)
    idle = root / "idle.jsonl"
    idle.write_text(rows[0] * EVENTS)
    reject("no_clock", command(base, "flat", trace=idle), "no checked edge")
    row = json.loads(rows[141])
    del row["expect"]["tag_q"]
    rows[141] = json.dumps(row) + "\n"
    gap = root / "gap.jsonl"
    gap.write_text("".join(rows))
    reject("omitted_output", command(base, "leaf", trace=gap), "event 142")
    reject("changed_model", command(base, "leaf", model=root / "early/local"), "model mismatch: LabTagged.v")
    # Deliberately pin each variant so it reaches elaboration. Keep the real
    # mapped instance, all seven expected connections, and the trace intact.
    bad_models = {}
    for name, content, reason in model_variants((base / "local/LabTagged.v").read_text()):
        folder = root / name
        folder.mkdir()
        model = folder / "LabTagged.v"
        model.write_text(content)
        bad_models[name] = digest(model)
        plan = json.loads((base / "leaf.plan.json").read_bytes())
        plan["model"]["files"][model.name] = bad_models[name]
        (folder / "leaf.plan.json").write_text(json.dumps(plan))
        reject(name, command(folder, "leaf", netlist=base / "leaf.json", model=folder), reason)
    data = json.loads((base / "flat.json").read_bytes())
    data["modules"][TOP]["cells"].popitem()
    missing = root / "missing.json"
    missing.write_text(json.dumps(data))
    reject("lost_register", command(base, "flat", netlist=missing), "mapped cell inventory mismatch")
    # Both flattened designs replay correctly and have the same declared cell inventory.
    reject("stale_receipt", [*command(base, "flat", netlist=root / "rerouted/flat.json"),
                             "--receipt", base / "flat.receipt.json"], "receipt does not match")
    return reasons, bad_models


def exercise(compiler, root):
    trace = root / "vectors.jsonl"
    trace.write_text(vectors())
    tools = dict(compiler=digest(compiler), yosys=run("yosys", "-V").strip(),
                 iverilog=run("iverilog", "-V").splitlines()[0])
    results = {}
    for case in CASES:
        work = root / case
        build(compiler, work, case)
        views = {v: verify(work, case, v) for v in ("flat", "leaf")}
        row = views["leaf"]
        print(case, row["mismatches"], "wrong events,", len(row["pins"]["mismatches"]), "wrong links")
        results[case] = views
    reasons, bad_models = rejected(root)
    require(tools["compiler"] == digest(compiler), "compiler changed during run")
    return dict(tools=tools, results=results, trace=digest(trace), source=digest(EXAMPLE / "Tagged.xum"),
                rejected=reasons, bad_models=bad_models)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--out", type=Path, help="new output directory")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory() as tmp:
        root = (args.out or Path(tmp) / "run").resolve()
        root.mkdir(parents=True)
        report = exercise(args.compiler.resolve(strict=True), root)
        (root / "results.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
        if args.compare:
            prior = json.loads((HERE / "results.json").read_bytes())
            if prior["tools"]["compiler"] != report["tools"]["compiler"]:
                print("Compiler changed. Comparing all other fields.")
                prior["tools"]["compiler"] = report["tools"]["compiler"]
            require(prior == report, "different pipeline replay")


if __name__ == "__main__":
    main()
