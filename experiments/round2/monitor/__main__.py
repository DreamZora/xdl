"""Compare full-pin and named conditional checks over real interpreter samples."""
import argparse
import json
from pathlib import Path
import platform

from ...stage7d.measure import digest, version
from .runner import run
from .workloads import workloads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--quick", action="store_true", help="subset without mutations")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--cost", type=Path, help="also measure 101 alternating pairs")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    tools = dict(compiler=digest(compiler), xumi=version(compiler, "--version"),
                 python=platform.python_version())
    result = dict(quick=args.quick, tools=tools, designs={})
    samples = dict(tools=tools, columns=["pins_ns", "named_ns"], pairs={})
    for task in workloads(args.quick):
        data, latency = run(task, compiler, args.quick, 101 if args.cost else 0)
        result["designs"][task.name] = data
        samples["pairs"][task.name] = latency
        faults = data.get("faults", {})
        hits = sum(f["named"] is not None for f in faults.values())
        print(f"{task.name}: {data['edges']} samples, {hits}/{len(faults)} named fault hits")
    if digest(compiler) != tools["compiler"]:
        raise ValueError("compiler changed during experiment")
    for file, data in ((args.json, result), (args.cost, samples)):
        if file:
            file.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
