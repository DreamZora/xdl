"""Alternate release binaries under the existing 3 GiB / 180 second guards."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..n4b.scale.native import budget, run
from ..stage7d.measure import digest
from . import fixture


def cold(work, compiler, name, args):
    refusal = name == "89"
    raw, row = run(work, [compiler, *args, "--sim", "vectors.jsonl"],
                   "E_TARGET" if refusal else None)
    if refusal:
        if not row["diagnostic"].startswith("Fabric.xdl:1:8: E_TARGET: Fabric: simulation expansion"):
            raise ValueError(row)
    else:
        lines = iter(raw.splitlines())
        with (work / "vectors.jsonl").open() as stream:
            for i, line in enumerate(stream, 1):
                vector = json.loads(line)
                want = dict(sample=i, before=vector.get("before"), after=vector["expect"])
                if json.loads(next(lines)) != want:
                    raise ValueError(f"{name}: first mismatch at sample {i}")
        footer = dict(engine="interpreter", samples=i, checked=i, status="ok")
        if json.loads(next(lines)) != footer or next(lines, None) is not None:
            raise ValueError("bad footer or suffix")
        row["samples"] = i
    return row


def probe(work, binary):
    raw, _ = run(work, [binary, "--ignored", "--nocapture", "--exact", "probe"])
    row, = [json.loads(line) for line in raw.splitlines() if line.startswith(b"{")]
    if row["instrumented"]:
        raise ValueError("instrumented probe")
    return row


def measure(work, binaries, name, rounds, mode):
    args, identity = fixture(work, name)
    series = {key: [] for key in binaries}
    shapes = {}
    for i in range(rounds):
        for key in list(binaries)[::1 if i % 2 == 0 else -1]:
            binary = binaries[key]
            row = cold(work, binary, name, args) if mode == "cli" else probe(work, binary)
            timing = {k: v for k, v in row.items() if k.endswith("_ns") or k in ("ns", "peak_kib")}
            shape = {k: v for k, v in row.items() if k not in timing}
            if shapes.setdefault(key, shape) != shape:
                raise ValueError(f"{key}: unstable identity")
            series[key].append(timing)
        print(mode, name, i+1, flush=True)
    if mode == "cli" and shapes["base"] != shapes["new"]:
        raise ValueError("trace or guard mismatch")
    return dict(input_sha256=identity, checks=shapes, samples=series)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--base", type=Path, required=True)
    cli.add_argument("--new", type=Path, required=True)
    cli.add_argument("--mode", choices=("cli", "probe", "program"), required=True)
    cli.add_argument("--rounds", type=int, default=7)
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    budget()
    binaries = dict(base=args.base.resolve(strict=True), new=args.new.resolve(strict=True))
    report = dict(mode=args.mode, rounds=args.rounds, cpus=sorted(os.sched_getaffinity(0)),
                  binaries={k: digest(p) for k, p in binaries.items()}, cases={})
    args.json.parent.mkdir(parents=True, exist_ok=True)
    cases = {"cli": ["16", "88", "89", "tree"], "probe": ["16", "88", "tree"], "program": ["tree"]}
    for name in cases[args.mode]:
        with TemporaryDirectory() as tmp:
            report["cases"][name] = measure(Path(tmp), binaries, name, args.rounds, args.mode)
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
