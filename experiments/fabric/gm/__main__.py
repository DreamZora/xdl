"""Offline device data authoring. Accept no design or routing inputs."""

from argparse import ArgumentParser
from collections import Counter
import gc
import json
from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True, help="trusted Peppercorn checkout")
    parser.add_argument("--out", type=Path, required=True, help="new package directory")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("output directory already exists")
    # These are the database vendor's definitions. Only the pack author
    # imports them; the compiler and the resulting package contain no code
    # from the source checkout.
    root = args.database.resolve(strict=True)
    for name in ("chip.py", "die.py", "timing.py"):
        if not (root / "gatemate" / name).is_file():
            parser.error(f"missing database module: {name}")
    sys.path.insert(0, str(root / "gatemate"))
    import chip
    from . import cpe, io, layout, ram
    from .switches import Database
    from .timing import cell_timing

    if chip.get_version() != 1.15 or not chip.check_dly_available():
        parser.error("expected Peppercorn 1.15 and worst_spd delay data")
    device = chip.get_device("CCGM1A1")
    timings = chip.get_timings("worst_spd")
    db = Database(device, timings)
    # The database builds millions of short-lived connection objects. They
    # are acyclic and released together when the offline command finishes.
    gc.disable()
    connections = device.get_connections()
    sites = [*io.sites(db), *cpe.sites(db), *ram.sites(db)]
    counts = Counter(site["kind"] for site in sites)
    expected = {"input": 162, "output": 162, "clock": 4, "lut": 20480,
                "dff": 20480, "ram_hold_2048x10": 32}
    if counts != expected:
        raise ValueError(f"incomplete site map: {counts}")
    with TemporaryDirectory(dir=args.out.parent) as work:
        package = Path(work) / "data"
        package.mkdir()
        with (package / "switches.bin").open("xb") as output:
            composite = db.write(output, connections)
        with (package / "switches.bin").open("rb") as stream:
            checksum = sha256()
            while chunk := stream.read(1 << 20):
                checksum.update(chunk)
        info = {
            "switches_sha256": checksum.hexdigest(),
            "schema": 1, "part": "ccgm1a1", "package": "fbga324",
            "revision": "peppercorn-1.15-worst_spd-composite-1", "lut_inputs": 2,
            "wires": db.count, "bits": layout.BITS, "ones": [],
            "sites": sites, "recipe": layout.recipe(),
            "timing": {**cell_timing(timings), "composite": composite},
        }
        with (package / "device.json").open("x", encoding="utf-8") as out:
            json.dump(info, out, separators=(",", ":"))
            out.write("\n")
        package.rename(args.out)
    print(json.dumps({"sites": counts, "wires": db.count, "switches": db.switches,
                      "bits": layout.BITS}))


if __name__ == "__main__":
    main()
