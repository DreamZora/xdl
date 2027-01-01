"""Prepare pure device data offline; takes no circuit or implementation inputs."""

import argparse
import json
from hashlib import sha256
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from .database import Database, timing_table
from .hard import hard_sites
from .sites import io_sites, logic_sites
from .timing import cell_timing


# Chip ID, physical wires, LCs, 4K RAMs, MAC16s, package pads, CRAM + BRAM bits.
PARTS = {
    "hx1k-tq144": ("1k", 27682, 1280, 16, 0, 96, 256768),
    "hx8k-ct256": ("8k", 135174, 7680, 32, 0, 206, 1079808),
    "up5k-sg48": ("5k", 103383, 5280, 30, 8, 39, 831488),
}


def prepare(chipdb, target, out):
    part, package = target.split("-")
    die, wires, lcs, rams, macs, pads, bits = PARTS[target]
    delays = timing_table(chipdb / f"timings_{part}.txt")
    with (out / "switches.bin").open("xb") as stream:
        db = Database(chipdb / f"chipdb-{die}.txt", die, package, delays, stream)
    sites = [*io_sites(db), *logic_sites(db), *hard_sites(db)]
    counts = Counter(site["kind"] for site in sites)
    if (db.layout.bits != bits or db.count != wires or counts["lut"] != lcs
            or counts["dff"] != lcs or counts["ram_fall_256x16"] != rams
            or counts["umul_8x8"] != macs or counts["input"] != pads
            or counts["output"] != pads or not counts["clock"]):
        raise ValueError(f"{target}: unexpected geometry ({db.layout.bits}, {db.count}, {counts})")
    with (out / "switches.bin").open("rb") as stream:
        checksum = sha256()
        while chunk := stream.read(1 << 20):
            checksum.update(chunk)
    data = dict(
        switches_sha256=checksum.hexdigest(),
        schema=1, part=part, package=package, revision="icestorm-20250207-xumi-2",
        lut_inputs=4, wires=wires, bits=bits, ones=sorted(set(db.defaults())),
        sites=sites, recipe=db.layout.recipe,
        timing=cell_timing(chipdb / f"timings_{part}.txt", multiply=bool(macs)),
    )
    with (out / "device.json").open("x", encoding="ascii") as stream:
        json.dump(data, stream, separators=(",", ":"))
        stream.write("\n")
    print(json.dumps(dict(part=target, sites=counts, bits=bits, wires=wires, switches=db.switches)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--part", choices=PARTS, required=True)
    parser.add_argument("--chipdb", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"output already exists: {args.out}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.out.parent) as temp:
        stage = Path(temp) / "data"
        stage.mkdir()
        prepare(args.chipdb, args.part, stage)
        stage.rename(args.out)


if __name__ == "__main__":
    main()
