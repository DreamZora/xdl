"""Simulate all three routed HX1K images or replay only the archived bitstreams."""
import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from ..evidence import read_bytes, read_json
from ..stage33b.__main__ import digest, run
from . import ARCHIVE_REVISION, PCF, SEEDS, stimulus
from .decode import audit_route, inject, replay


def tools(model):
    binaries = ("icepack", "iceunpack", "icebox_vlog", "iverilog", "vvp", "yosys")
    files = {name: Path(shutil.which(name)).resolve() for name in binaries}
    for name in ("icebox.py", "iceboxdb.py"):
        files[name] = files["icebox_vlog"].with_name(name)
    return {k: digest(path) for k, path in dict(files, model=model, pcf=PCF).items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--routes", type=Path, help="66a directory containing seed41 through seed43")
    inputs.add_argument("--archive", action="store_true", help="replay archived bits without routing")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    require(not any(args.out.iterdir()), f"expected empty output directory: {args.out}")
    rows, reference = stimulus()
    model = Path(os.environ["XUMI_ICE_ROOT"]) / "share/yosys/ice40/cells_sim.v"
    report = dict(reference=reference, tools=tools(model), images={})
    if args.compare or args.archive:
        expected = read_json(ARCHIVE_REVISION, "experiments/stage66replay/results.json")
    for seed in SEEDS:
        name = f"seed{seed}"
        work = args.out / name
        work.mkdir()
        if args.archive:
            raw = gzip.decompress(read_bytes(ARCHIVE_REVISION, f"experiments/stage66replay/{name}.bin.gz"))
            require(sha256(raw).hexdigest() == expected["images"][name]["nominal"]["files"]["chip.bin"],
                    f"different archived bitstream for {name}")
            (work / "chip.bin").write_bytes(raw)
        else:
            route = args.routes / name
            run(work, "icepack", (route / "design.asc").resolve(), "chip.bin")
            raw = (work / "chip.bin").read_bytes()
            (args.out / (name + ".bin.gz")).write_bytes(gzip.compress(raw, mtime=0))
        clean, ok = replay(work, model, rows)
        if not args.archive:
            clean["route"] = audit_route(route, work, clean["site"])
        altered, bad = replay(inject(work), model, rows, fault=True)
        report["images"][name] = dict(nominal=clean, fault=altered)
        for key, trace in (("nominal", ok), ("fault", bad)):
            require(report.setdefault(key, trace) == trace, f"seed-dependent {key} trace")
        print(name, clean["site"], ok["events"], "events,", bad["changed_events"],
              "differences with READ_MODE=1", flush=True)
    require(len({v["nominal"]["files"]["chip.bin"] for v in report["images"].values()}) == 3,
            "identical images")
    (args.out / "results.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    if args.compare or args.archive:
        if args.archive:
            for pair in expected["images"].values():
                del pair["nominal"]["route"]
        require(report == expected, "different digital replay")


if __name__ == "__main__":
    main()
