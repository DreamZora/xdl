"""Independent offline review of a new HX8K run against the full rehearsal."""
import argparse
import gzip
from hashlib import sha256
import json
from pathlib import Path

from .check import (DATABASE, MODEL, coverage, digest, socket, validate)
from .oracle import CODE, HERE, LIBS, require


RELEASE = "435753679542f7fb3eb21c759107b3742413fc41352154c8e3b70876067e2e4f"
REFERENCE = "e01f6a0a486ed070b655be09fe3fe92a07fc37fb650f42742c78920a0682a5a6"
REJECTED = "c953e55902b2d8f49b08f58ddd720525b72a7379bfe58e498bddbec90764a220"


def historical():
    for name, expected in (("rehearsal", REFERENCE), ("rejected-carry", REJECTED)):
        require(digest(HERE / (name + ".json")) == expected, "altered prior run")
    base = json.loads((HERE / "rehearsal.json").read_bytes())
    rejected = json.loads((HERE / "rejected-carry.json").read_bytes())
    require(rejected["traces"]["routed"]["accepted"] is False and
            rejected["layout"]["floating_carry"] == ["X11/Y15/lc4"], "diagnostic accepted")
    for key in ("compiler", "sources", "tools", "coverage", "model", "database"):
        require(rejected[key] == base[key], "different diagnostic inputs")
    sources = [HERE / name for name in ("Board.xdl", "boot.S", "board.pcf", "bench.v")] + LIBS
    require({f.name: digest(f) for f in sources} == base["sources"], "system sources changed")
    boot = b"".join(word.to_bytes(4, "little") for word in CODE)
    require(sha256(boot).hexdigest() == base["digests"]["boot.bin"] and
            sha256(socket().encode()).hexdigest() == base["digests"]["socket.pcf"], "firmware or socket")
    valid, fault = (validate(gzip.decompress((HERE / (name+".trace.gz")).read_bytes()).decode(), flag)
                    for name, flag in (("nominal", False), ("bad", True)))
    require(valid != fault and base["traces"] == dict(
        board=valid, mapped=valid, routed=valid, nominal=valid, bad=fault, restored=valid), "lost trace")
    require(base["model"] == MODEL and base["database"] == DATABASE and
            base["coverage"] == coverage(), "wrong model or incomplete coverage")
    return base


def review(record, sha):
    base = historical()
    require(sha == RELEASE and sha != base["compiler"]["sha256"]
            and record["compiler"] == dict(sha256=sha, version="xdl 1.0.1"), "wrong release")
    for k in base.keys() - {"compiler"}:
        require(base[k] == record[k], "changed " + k)
    require(base.keys() == record.keys(), "unexpected records")
    return dict(cycles=record["coverage"]["cycles"], observations=record["coverage"]["observations"],
                blocks=record["layout"]["routed"]["ICESTORM_RAM"],
                lc=record["layout"]["routed"]["ICESTORM_LC"],
                first_difference=record["coverage"]["first_difference"])


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--record", type=Path, default=HERE / "results.json")
    cli.add_argument("--compiler", type=Path, help="also check this installed program")
    cli.add_argument("--historical", action="store_true", help="recheck the original 1.0.0 runs only")
    args = cli.parse_args()
    if args.historical:
        print(historical()["coverage"])
    else:
        data = json.loads(args.record.read_bytes())
        print(review(data, digest(args.compiler) if args.compiler else RELEASE))
