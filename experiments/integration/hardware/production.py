"""Bind new profile outputs to the exact circuits already replayed in this integration."""
import argparse
from pathlib import Path

from ...stage72 import encode
from ...stage74 import digest
from ...stage74.report import require
from ...stage82delivery import read
from ...stage88equiv import OUTPUTS, SYSTEMS
from ...stage88release.prepare import save
from ..build import FINAL, identity
from . import HERE, RESULT
from .__main__ import review as review_hardware

ARCHIVE = HERE / "production.json.gz"
PROFILE = b'\n[profile.release]\nlto = "thin"\nopt-level = 2\ncodegen-units = 1\n'


def compare(first, final, initial, candidate):
    before = identity(first)
    after = identity(final, production=True)
    old, new = first / "B", final / "B"
    require(before["programs"]["A"] == after["programs"]["A"], "RC2 changed")
    require((old / "Cargo.toml").read_bytes() + PROFILE == (new / "Cargo.toml").read_bytes(),
            "unexpected release profile")
    for folder in (old, new):
        require((folder / "src").is_dir(), "missing sources")

    def sources(root):
        return {p.relative_to(root): digest(p) for p in [root / "Cargo.lock", *root.rglob("*.rs")]
                if "target" not in p.relative_to(root).parts}

    require(sources(old) == sources(new), "changed Rust code or dependencies")
    data = read(candidate / "outputs.json.gz")
    require(data["build"] == after, "wrong final program")
    for name in SYSTEMS:
        for fmt in OUTPUTS:
            path = Path("exports") / name / "B" / fmt
            require((initial / path).read_bytes() == (candidate / path).read_bytes() and
                    digest(candidate / path) == data["exports"][name]["B"]["files"][fmt],
                    f"{name}/{fmt} differs from replayed bytes")
    data["faults"] = read(candidate / "faults.json")
    data["reused"] = dict(archive=digest(RESULT), from_build=before, files=24, new_replays=0)
    return data


def review(data=None):
    if data is None:
        data = read(ARCHIVE)
    base = read(RESULT)
    review_hardware(base)
    final = read(FINAL)
    require(data["build"] == final and data["programs"] == final["programs"] and
            final["programs"]["B"] != base["programs"]["B"], "wrong profile")
    require(data["reused"] == dict(archive=digest(RESULT), from_build=base["build"],
                                    files=24, new_replays=0) and "hardware" not in data,
            "incorrect replay attribution")
    for key in ("exports", "edges", "mapping", "probes", "guards"):
        require(encode(data[key]) == encode(base[key]), key)
    require(data["faults"] == dict(base["faults"], compiler=data["programs"]["B"]),
            "external faults")
    return dict(programs=data["programs"], files=24, new_replays=0, reused_replays=24, faults=6)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", type=Path, nargs=4,
                        metavar=("FIRST_BUILD", "FINAL_BUILD", "FIRST_RUN", "FINAL_RUN"))
    parser.add_argument("out", nargs="?", type=Path, default=ARCHIVE)
    args = parser.parse_args()
    if args.compare:
        record = compare(*(p.resolve() for p in args.compare))
        print(review(record))
        save(args.out, record)
    else:
        print(review(read(args.out)))
