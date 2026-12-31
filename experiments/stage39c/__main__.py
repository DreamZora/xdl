"""Run warm/cold edits and map both consumers of a synchronous write-through read."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import mkdtemp
import shutil

from ..stage33b.__main__ import digest
from . import DESIGNS, HERE, require
from .hardware import evaluate
from .project import BUILDS, snapshots


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--rtl", type=Path, default=Path("target/forward/release/xumi"))
    parser.add_argument("--word", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    builds = dict(zip(BUILDS, [exe.resolve(strict=True) for exe in (args.compiler, args.rtl, args.word)]))
    tools = {k: Path(shutil.which(k)).resolve() for k in ("yosys", "yosys-abc", "iverilog", "vvp")}
    model = tools["yosys"].parents[1]/"share/yosys/ice40/cells_sim.v"
    tools.update(model=model, **builds)
    hashes = {k: digest(p) for k, p in tools.items()}
    base = Path("target/stage39c")
    base.mkdir(exist_ok=True, parents=True)
    work = Path(mkdtemp(dir=base, prefix="run-")).resolve()
    print(work, flush=True)
    report = dict(tools=hashes, designs={})
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {}
        for d in DESIGNS:
            directory = work/d.top
            record, unique, traces = snapshots(directory, d, builds)
            report["designs"][d.top] = record
            print(d.top, record["first"], "outputs", len(unique), flush=True)
            jobs[d.top] = [pool.submit(evaluate, directory/str(i), d, k, text, traces, model)
                           for i, (k, text) in enumerate(unique.items())]
        for name, group in jobs.items():
            outputs = report["designs"][name]["hardware"] = []
            for job in group:
                row = job.result()
                print(name, row["mode"], row["fmt"], row["cells"], flush=True)
                outputs.append(row)
    require(hashes == {k: digest(p) for k, p in tools.items()}, "changed binary or model")
    (work/"results.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    if args.compare:
        archive = json.loads((HERE/"results.json").read_bytes())
        for k in BUILDS:
            if hashes[k] != archive["tools"][k]:
                print(k, hashes[k], "differs from archive", archive["tools"][k])
            archive["tools"][k] = hashes[k]
        require(report == archive, "different input, mapping, tool or result")


if __name__ == "__main__":
    main()
