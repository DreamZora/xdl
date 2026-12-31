"""Check elaborated sharing, locked edits, purity diagnostics and paired simulation."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import mkdtemp

from xumi_tools.project import build, digest, encoded
from ..stage30c.measure import run, load
from ..stage45a.project import verify_sim
from . import EXAMPLE, HERE, MODES, command, prepare, require, rows
from .edits import apply_edits
from .faults import probe
from .purity import check_graph


def evaluate(work, engines, mode, timings):
    exe = engines["interpreter"]
    prepare(work, mode)
    baseline, edits = apply_edits(work, exe, mode, timings)
    run(work, *command(exe, mode), "--emit", "netmap", "-o", "map.json")
    graph = check_graph(mode, baseline, load(work/"map.json")["paths"])
    trace = baseline.report["units"]["@root"]["traces"]["stream"]
    logs = {}
    for name, compiler in engines.items():
        output = run(work, *command(compiler, mode), "--sim", "rows.jsonl",
                     "--engine", name, "--batch-size", "37")
        records = list(map(json.loads, output.splitlines()))
        logs[name] = sha256(encoded(records)).hexdigest()
        verify_sim(records, rows(mode), name)
    require(logs["interpreter"] == trace["sha256"], "project vs direct trace")
    return dict(graph=graph, edits=edits, logs=logs, checked=trace["checked"],
                oracle=digest(work/"rows.jsonl"), netmap=digest(work/"map.json"))


def verify(cases, hardware):
    require(set(cases) == set(hardware) == set(MODES), "missing case")
    for mode, case in cases.items():
        hw = hardware[mode]
        require(hw["lock"] == case["edits"]["prime"]["lock"] and hw["netmap"] == case["netmap"]
                and hw["oracle"] == case["oracle"] and hw["samples"] == case["checked"]*2-1,
                f"hardware mismatch for {mode}")
    require(cases["user"]["logs"] == cases["std"]["logs"] == cases["inline"]["logs"],
            "unexpected semantic change")
    require(cases["user"]["edits"]["swap"] == cases["swap"]["edits"]["prime"]
            and cases["user"]["logs"] != cases["swap"]["logs"], "swap not exercised")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    engines = dict(interpreter=args.compiler.resolve(strict=True), orc=args.orc.resolve(strict=True))
    base = Path("target/stage47f")
    base.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=base, prefix="paired-")).resolve()
    print(root, flush=True)
    versions = {key: digest(path) for key, path in engines.items()}
    project = build(EXAMPLE/"xumi.toml", engines["interpreter"], locked=True)
    timings, cases = {}, {}
    for mode in MODES:
        timings[mode] = {}
        cases[mode] = result = evaluate(root/mode, engines, mode, timings[mode])
        print(mode, result["checked"], "samples", len(result["edits"]), "edits/builds", flush=True)
    verify(cases, load(HERE/"hardware.json")["cases"])
    faults = probe(root/"user", engines)
    require(versions == {k: digest(v) for k, v in engines.items()}, "compiler changed")
    report = dict(versions=versions, example=digest(EXAMPLE/"xumi.lock"), cases=cases,
                  source=project.report["units"]["@root"]["sha256"], faults=faults)
    (root/"times_ns.json").write_bytes(encoded(timings))
    (root/"results.json").write_bytes(encoded(report))
    if args.compare:
        previous = load(HERE/"results.json")
        print("different compiler build", versions != previous["versions"])
        previous["versions"] = versions
        require(report == previous, "changed result")


if __name__ == "__main__":
    main()
