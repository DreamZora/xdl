"""Pair 1,000 incremental edits with clean builds and inspect exported hardware."""
import argparse
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory

from ...stage7d.interactive import percentiles
from ...stage7d.measure import digest, version
from .resources import resources
from .session import measure


def report(binary, rounds):
    cpu = next(x.split(":", 1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
               if x.startswith("model name"))
    identity = digest(binary)
    with TemporaryDirectory() as tmp:
        edits = measure(Path(tmp), binary, rounds)
    snapshots = resources(binary)
    for label in ("bias", "mirror", "shared", "undo_shared"):
        key = "base" if label == "undo_shared" else label
        for fmt, text_hash in edits["steps"][label]["outputs"].items():
            if text_hash != snapshots[key]["outputs"][fmt]["sha256"]:
                raise ValueError(f"{label}: inconsistent {fmt} across requests")
    if digest(binary) != identity:
        raise ValueError("compiler changed during test")
    return dict(compiler_sha256=identity, version=version(binary, "--version"),
                cpu=cpu, kernel=platform.release(), python=platform.python_version(),
                yosys=version("yosys", "-V"), snapshots=snapshots, edits=edits)


def summary(result):
    edits = result["edits"]
    print(result["snapshots"]["base"]["inventory"])
    print("edit cold P50/P95, warm P50/P95 in ms")
    for name, times in edits["times_ns"].items():
        values = [t for mode in ("cold", "warm") for t in percentiles(times[mode])]
        print(name, *(f"{v/1e6:.3f}" for v in values))
    print("memory (KiB)", edits["memory_kib"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--rounds", type=int, default=100)
    parser.add_argument("--json", type=Path)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.summary:
        summary(json.loads(args.summary.read_text()))
        return
    compiler = args.compiler.resolve(strict=True)
    if args.rounds < 1 or (args.json and args.json.resolve() == compiler):
        parser.error("choose positive rounds and a different output path")
    result = report(compiler, args.rounds)
    summary(result)
    if args.json:
        args.json.write_text(json.dumps(result, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
