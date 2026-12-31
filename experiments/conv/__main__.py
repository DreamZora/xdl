"""Reproduce a tiled convolution, or export the Xumi project and pin vectors."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage7d.measure import digest, version
from ..stage8b.simulation.trace import samples
from . import faults
from .hardware import replay
from .oracle import corpus
from .project import INPUTS, OUTPUTS, materialize
from .runner import verify

TARGETS = ("sv", "v", "rtlil", "gates")


def sources(work):
    return {p.name: digest(p) for p in sorted(work.glob("*.xdl"))}


def run(binary, orc, jobs, quick, export):
    hashes = dict(compiler=digest(binary), orc=digest(orc) if orc else None)
    rows, sections = corpus(quick)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = materialize(work, binary)
        report = dict(quick=quick, binaries=hashes, version=version(binary, "--version"),
                      sources=sources(work), interpreter=verify(work, cmd, rows, sections, orc))
        if export:
            export.mkdir(parents=True, exist_ok=True)
            if any(export.iterdir()):
                raise ValueError(f"{export} is not empty")
            materialize(export, binary)
            (export / "args.json").write_text(json.dumps(cmd[1:]) + "\n")
            (export / "vectors.jsonl").write_text(samples(rows))
            (export / "expected.jsonl").write_text("".join(
                json.dumps(dict(row, sample=i)) + "\n" for i, row in enumerate(rows, 1)))
    print(f"{len(rows)} rising edges, {len(rows)*2} events, "
          f"ORC {report['interpreter']['orc']}", flush=True)
    if not quick:
        report["tools"] = dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))

        def target_replay(target):
            with TemporaryDirectory() as tmp:
                work = Path(tmp)
                cmd = materialize(work, binary)
                if sources(work) != report["sources"]:
                    raise ValueError("source changed between targets")
                data = replay(work, cmd, target, INPUTS, OUTPUTS, rows)
                print(target, "raw + mapped PASS", data["mapped"], flush=True)
                return data

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            report["hardware"] = dict(zip(TARGETS, pool.map(target_replay, TARGETS)))
            mixed, _ = corpus(quick=True)
            runs = pool.map(lambda k: faults.check(binary, k, mixed), faults.MUTATIONS)
            report["mutations"] = dict(zip(faults.MUTATIONS, runs))
        print(len(report["mutations"]), "source mutations in interpreter and SV passed")
    if hashes != dict(compiler=digest(binary), orc=digest(orc) if orc else None):
        raise ValueError("compiler changed during replay")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--orc", type=Path, help="check rejection by an LLVM-enabled build")
    parser.add_argument("--quick", action="store_true", help="mixed layer, interpreter only")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--export", type=Path, help="write sources and vectors to an empty directory")
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    orc = args.orc.resolve(strict=True) if args.orc else None
    if args.jobs < 1 or (args.json and args.json.resolve() in (binary, orc)):
        parser.error("need positive job count and a separate report path")
    report = run(binary, orc, args.jobs, args.quick, args.export)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
