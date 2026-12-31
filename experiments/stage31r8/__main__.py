"""Validate R8 firmware and cache scope through declarative Xumi project builds."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.project import digest, encoded
from ..syntax.verify_rtl import ROOT
from .fixtures import LAYOUTS, materialize, require
from .projects import UNITS, check_lock, check_traces, layouts, states
from .switch import switch

ARCHIVE = Path(__file__).with_name("results.json")


def relocated(base, compiler, records, initial):
    """Move the complete packages away from their original locations; use no cache."""
    relocated_dir = base / "relocated"
    relocated_dir.mkdir()
    replayed = {}
    for program in ("original", "dirty"):
        original = base / program
        dest = relocated_dir / program
        original.rename(dest)
        try:
            for mode in (("off", "handoff", "switch") if program == "original" else
                         ("off", "handoff")):
                path = dest / f"{mode}.toml"
                key = f"{program}/{mode}"
                scan = mode == "switch"
                expected = initial if scan else records[key]
                lock = check_lock(path, compiler, "original/off" if scan else key)
                require(lock == expected["lock"], f"{key} contains absolute paths")
                cmd = [sys.executable, "-m", "xumi_tools.project", path, "--compiler", compiler,
                       "--events", "--locked"]
                process = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=120)
                require(process.returncode == 0 and not process.stderr, process.stderr[:500])
                units = json.loads(process.stdout)["units"]
                states(units, UNITS)
                counts = {"scan": 256} if scan else LAYOUTS[key]["events"]
                traces = check_traces(units, counts)
                if scan:
                    require(traces["scan"]["sha256"] == initial["trace"], traces)
                else:
                    require(traces == expected["traces"], key)
                artifacts = {k: v["sha256"] for k, v in units.items()}
                require(artifacts == expected["outputs" if scan else "artifacts"], key)
                replayed[key] = sum(counts.values())
        finally:
            dest.rename(original)
    relocated_dir.rmdir()
    return replayed


def run(base, compiler):
    fingerprint = digest(compiler)
    paths, first = materialize(base, compiler)
    records = layouts(base, paths, compiler)
    count = sum(row["checked"] for entry in records.values() for row in entry["traces"].values())
    require(count == 63362, count)
    changes = switch(base / "original", compiler, first)
    extra = switch(base / "original", compiler, first, reuse_unused=True)
    require(extra == changes, "opt-in reuse produced different states, traces or diagnostics")
    moved = relocated(base, compiler, records, changes["initial"])
    require(digest(compiler) == fingerprint, "compiler changed")
    return dict(compiler=fingerprint, layouts=records, events=count, switch=changes,
                opt_in_same=True, moved=moved)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path, help="keep generated fixtures in a new folder")
    parser.add_argument("--save", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="xumi-r8-images-") as tmp:
        base = Path(tmp)
        if args.out:
            args.out.mkdir(parents=True)
            base = args.out.resolve()
        report = run(base, args.compiler.resolve(strict=True))
    if args.compare:
        previous = json.loads(ARCHIVE.read_bytes())
        previous["compiler"] = report["compiler"]
        require(previous == report, "changed results since the archived build")
    if args.save:
        with args.save.open("xb") as out:
            out.write(encoded(report))
    print(report["events"], "checked events,", len(report["switch"]["faults"]),
          "negative cases, two cache modes, relocated CLI passed")


if __name__ == "__main__":
    main()
