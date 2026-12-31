"""Measure actual Xumi compilation, exports and guards, including runnable M."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest, version
from . import IMAGES, SIZES, project
from .count import inventory, simulation_records
from .native import budget, run, simulate

CASES = sorted((*SIZES, 88, 89, 1007, 1008))


def measure(work, compiler, n, legacy_records=False):
    graph, args = project(work, n)
    cmd = [compiler, *args]
    costs = {}
    raw, costs["ir"] = run(work, [*cmd, "--emit", "ir"])
    ir = json.loads(raw)
    stats, paths, clocks = inventory(n, graph, ir)
    if not legacy_records:
        stats["simulation_records"] = simulation_records(stats, paths, ir)
    del ir, raw
    beyond = stats["children"] > 65536
    raw, costs["timing"] = run(work, [*cmd, "--timing", "clock.xumt", "--emit", "timing"],
                               "E_LIMIT" if beyond else None)
    if not beyond:
        timing = json.loads(raw)
        bound = {item["instance"] for item in timing["clock_bindings"] if item["root_port"] == "clk"}
        if bound != clocks or len(timing["clock_bindings"]) != len(bound) or len(timing["clocks"]) != 1:
            raise ValueError("different clock binding")
        del timing
    raw, costs["map"] = run(work, [*cmd, "--emit", "map"])
    mapping = json.loads(raw)
    sources = {p.name: digest(p) for p in work.glob("*.xum")}
    if (mapping["sources"] != sources or mapping["definitions"].keys() != set(paths.values())
            or mapping["paths"] != (None if beyond else paths)
            or mapping["images"] != {k: digest(work/v) for k, v in IMAGES.items()}):
        raise ValueError("incorrect mapping or stale sources")
    refused = stats.get("simulation_records", stats["records"]) > 1 << 20 or stats["names"] > 64 << 20
    costs["interpreter"] = simulate(work, cmd, n, None if n in (2, 16) else 4 if refused else n+6,
                                    refuse=refused)
    for fmt in ("v", "sv", "rtlil", "gates"):
        data, costs[fmt] = run(work, [*cmd, "--emit", fmt])
        if len(re.findall(b"^module ", data, re.M)) != len(mapping["definitions"]):
            raise ValueError(f"dropped definitions in {fmt}")
        if fmt in ("sv", "v") and costs[fmt]["sha256"] != mapping["outputs"][fmt]["sha256"]:
            raise ValueError(f"output mismatch {fmt}")
        del data
    return dict(stats=stats, costs=costs, flattened=not beyond, sources=len(sources), images=mapping["images"],
                source_sha256=sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--legacy-records", action="store_true",
                     help="check the pre-stage-23 expansion guard with a historical compiler")
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    budget()
    compiler = args.compiler.resolve(strict=True)
    result = dict(compiler=digest(compiler), version=version(compiler, "--version"), cases={})
    sizes = CASES if args.legacy_records else sorted((*CASES, 99, 100))
    for n in ([2] if args.quick else sizes):
        with TemporaryDirectory() as tmp:
            item = measure(Path(tmp), compiler, n, args.legacy_records)
            print(n, item["stats"]["children"], item["costs"]["interpreter"]["status"], flush=True)
            result["cases"][str(n)] = item
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
