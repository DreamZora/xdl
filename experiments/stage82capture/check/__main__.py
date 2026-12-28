"""Run a Capture submission in an empty sandbox and keep the first failure."""
import argparse
import json
from pathlib import Path
import shutil

from . import Audit, BASE, FORMATS, HERE, SEAL, SOURCES, digest, interpret, prepare, require
from .hardware import audit_map, hardware
from .faults import faults


def stable(doc):
    # Timings and peak memory are observations. The replay check covers the actual data.
    raw = json.loads(json.dumps(doc))
    raw.pop("compiler")
    for item in raw["runs"].values():
        del item["ns"], item["peak_kib"]
    return raw


def run(mode, work, source, compiler, compare):
    expected, contract = prepare(work, mode, source)
    audit = Audit(work, compiler)
    summary = dict(mode=mode, compiler=digest(compiler), seal=SEAL, events=len(expected),
                   tools={t: digest(Path(shutil.which(t))) for t in ("iverilog", "vvp", "yosys")},
                   sources={f: dict(sha256=digest(work/f), bytes=(work/f).stat().st_size,
                                    lines=len((work/f).read_bytes().splitlines())) for f in SOURCES},
                   runs=audit.stats)
    try:
        clean = interpret(audit, mode, expected)
        summary["mapping"] = audit_map(audit)
        summary["hardware"] = {}
        for fmt in FORMATS:
            summary["hardware"][fmt] = hardware(audit, mode, fmt, expected)
        summary["faults"] = faults(audit, mode, expected, contract, clean)
        require(digest(compiler) == summary["compiler"], "changed executable")
        require(all(digest(source/f) == digest(work/f) == summary["sources"][f]["sha256"]
                    for f in SOURCES), "changed submission")
        summary["ok"] = True
        if compare:
            require(stable(summary) == stable(json.loads((HERE/f"{mode}.json").read_bytes())),
                    "observation differs from the archived replay")
    except Exception as err:
        summary.update(ok=False, error=str(err))
        raise
    finally:
        (work/"results.json").write_text(json.dumps(summary, indent=2, sort_keys=True)+"\n")
    print(f"{mode}: {len(expected)} interpreter events and {len(FORMATS)*2} hardware replays verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["initial", "modified"])
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    run(args.mode, args.out.resolve(), args.source or BASE/args.mode, args.compiler.resolve(),
        args.compare)


if __name__ == "__main__":
    main()
