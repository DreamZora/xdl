"""Run the registered stage-102 jobs from a fresh local project per configuration."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...syntax.verify_rtl import run
from .edits import edits
from .hardware import export, hardware
from .project import census, prepare, simulate
from .reference import JOBS, trace


def replay(compiler, suite):
    report = {}
    for name, job in JOBS.items():
        n5 = name.startswith("n5")
        if (n5 and suite in ("small", "hardware")) or (not n5 and suite == "n5"):
            continue
        case = trace(job)
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            args = prepare(directory, compiler, job)
            stats = {}
            if suite != "hardware":
                stats["params"] = job.params
                stats["ir"] = census(directory, args, job, case)
                stats["simulation"] = simulate(directory, args, job, case, compare_image=n5)
            if not n5:
                paths = export(directory, args)
                if suite != "hardware":
                    stats["edits"] = edits(directory, args, job, case, paths)
                if suite in ("all", "hardware"):
                    stats["hardware"] = hardware(directory, paths, case)
            report[name] = stats
    if suite in ("all", "hardware"):
        report["tools"] = {tool: run(".", tool, "-V").splitlines()[0]
                           for tool in ("yosys", "iverilog", "vvp")}
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--suite", choices=("small", "hardware", "n5", "all"), default="all")
    opts = parser.parse_args()
    print(json.dumps(replay(str(opts.compiler.resolve()), opts.suite), indent=2, sort_keys=True))
