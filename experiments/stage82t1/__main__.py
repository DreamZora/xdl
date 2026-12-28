"""Rebuild all layouts, run post-route replays and keep path-by-path evidence."""
import argparse
import gzip
import json
from pathlib import Path
import shutil

from ..stage82capture.check import SEAL
from . import FAST, HERE, MODES, PERIODS, SEEDS, build, digest, inspect, place, require
from .paths import analyze
from .readback import execute


def check(out, fast):
    data = inspect(out, fast)
    timing = analyze(out, FAST if fast else PERIODS)
    for name, clock in timing["per_clock"].items():
        require((clock["min_slack_ps"] < 0) == fast and (clock["negative"] > 0) == fast,
                name+" SDF setup mismatch")
        if name == "sample_clk":
            require(clock["table_paths"] == clock["count"] and (clock["table_negative"] > 0) == fast,
                    name+" device estimate mismatch")
    return dict(data, timing=timing)


def archive(out, target, fast):
    label = out.parent.name+"-"+out.name
    for name in (["paths.json"] if fast else ["paths.json", "chip.bin"]):
        artifact = gzip.compress((out/name).read_bytes(), mtime=0)
        (target/f"{label}-{name}.gz").write_bytes(artifact)


def tools():
    return {name: digest(Path(shutil.which(name))) for name in (
        "yosys", "nextpnr-ice40", "icepack", "iceunpack", "icebox_vlog", "iverilog", "vvp")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    work, binary = args.out.resolve(), args.compiler.resolve()
    work.mkdir(exist_ok=True, parents=True)
    require(not any(work.iterdir()), "expected empty work directory")
    data = dict(seal=SEAL, compiler=digest(binary), tools=tools(), layouts={})
    (work/"evidence").mkdir()
    for mode in MODES:
        path = work/mode
        expected = build(path, mode, binary)
        layouts = data["layouts"][mode] = {}
        for seed, fast in [*((s, False) for s in SEEDS), (41, True)]:
            out = place(path, seed, fast)
            row = layouts[out.name] = check(out, fast)
            if not fast:
                row["readback"] = execute(out, mode, expected)
            archive(out, work/"evidence", fast)
            print(mode, out.name, row["clocks"], flush=True)
    require(data["compiler"] == digest(binary) and data["tools"] == tools(), "changed tool")
    (work/"results.json").write_text(json.dumps(data, indent=2, sort_keys=True)+"\n")
    if args.compare:
        known = json.loads((HERE/"results.json").read_bytes())
        known["compiler"] = data["compiler"]
        require(known == data, "different observations")
        for artifact in (work/"evidence").iterdir():
            require(gzip.decompress(artifact.read_bytes()) ==
                    gzip.decompress((HERE/"evidence"/artifact.name).read_bytes()), artifact.name)


if __name__ == "__main__":
    main()
