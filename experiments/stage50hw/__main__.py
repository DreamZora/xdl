"""Compare full-precision product expressions with integer, transaction and library oracles."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path

from experiments.legacy_release import source as v1_source
from . import cases
from .baseline import HERE, inventory, library, paired, parser, tools
from .runner import FAULTS, execute
from ..rtl_map.audit import require
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT


def jobs():
    for case in cases():
        yield case.key, case, None
        for key in FAULTS:
            if key.partition("-")[0] == case.key:
                yield "fault/"+key, case, key


def check(opts):
    exe, jit = (p.resolve(strict=True) for p in (opts.compiler, opts.orc))
    inputs, files = tools(opts), inventory()

    def process(name, case, mutation):
        result = execute(exe, jit, case, mutation, opts.quick)
        print(name, result["samples"], result["engines"], flush=True)
        if opts.out:
            save(opts.out/(name.replace("/", "-")+".json"), result)
        return name, result

    results = {}
    with ThreadPoolExecutor(max_workers=opts.jobs) as pool:
        running = {pool.submit(process, *plan): plan[0] for plan in jobs()}
        for future in as_completed(running):
            try:
                name, result = future.result()
                results[name] = result
            except Exception as exc:
                print(f"FAILED {running[future]}: {exc}", flush=True)
                raise RuntimeError(running[future]) from exc

    baseline_path = ROOT/HERE/"baseline.json"
    baseline = json.loads(baseline_path.read_bytes())
    require(baseline["files"] == files, "stale baseline sources")
    require(set(baseline["cases"]) == {c.key for c in paired()}, "incomplete library coverage")
    if not opts.quick:
        for tool in ("yosys", "iverilog"):
            require(baseline["tools"][tool] == inputs[tool], f"changed {tool}")

    for case in paired():
        name = case.key
        result = results[name]
        reference = baseline["cases"][name]
        require(result["vectors"] == reference["vectors"], f"{name}: different stimuli")
        # Both old and candidate build the old library. This also exercises
        # backward compatibility with existing source before replacing calls.
        replay = library(exe, jit, case, quick=True)
        require(dict(reference, cost={}) == replay, f"{name}: changed existing behavior")
    require(tools(opts) == inputs and inventory() == files, "changed candidate inputs")
    return dict(cases=results, files=files, tools=inputs, baseline=digest(ROOT/HERE/"baseline.json"))


def save(path, report):
    path.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


def main():
    cli = parser(__doc__)
    cli.add_argument("--out", type=Path, help="optional fresh directory for per-case results")
    cli.add_argument("--optimized", action="store_true", help="compare with the optimized gate archive")
    opts = cli.parse_args()
    if opts.optimized and not opts.compare:
        cli.error("--optimized selects the reference for --compare")
    if opts.out:
        opts.out.mkdir(parents=True)
    report = check(opts)
    if opts.compare:
        # Tuples in the independent models become arrays in the archive.
        report = json.loads(json.dumps(report))
        reference = "optimized.json" if opts.optimized else "results.json"
        saved = json.loads((ROOT/HERE/reference).read_bytes())
        saved["tools"].update(compiler=report["tools"]["compiler"], orc=report["tools"]["orc"])
        if opts.quick:
            expected = {k: dict(row, cost={}) for k, row in saved["cases"].items()}
            require(dict(saved, cases=expected, tools=report["tools"]) == report, "changed quick result")
        else:
            require(saved == report, "changed full result")
    if opts.json:
        protected = {opts.compiler.resolve(), opts.orc.resolve(), *(ROOT/p for p in report["files"]),
                     *(v1_source(p) for p in report["files"])}
        require(opts.json.resolve() not in protected, "use a separate report path")
        save(opts.json, report)


if __name__ == "__main__":
    main()
