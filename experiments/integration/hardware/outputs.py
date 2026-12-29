"""Match emitted bytes and read coordinates back from the development artifacts."""
import argparse
from pathlib import Path

from ...stage7d.measure import digest
from ...stage74.report import require
from ...stage88equiv import SYSTEMS
from ...stage88equiv.mapping import inspect
from ...stage88equiv.probes import crossed
from ...stage88equivd.edges import check
from ...stage88equivd.emit import generate
from ...stage88release.prepare import save
from ..build import binary, identity
from .guards import probe


def collect(build, installed, work, *, production=False):
    receipt = identity(build, production=production)
    programs = dict(A=installed, B=binary(build, "B"))
    require(installed.read_bytes() == binary(build, "A").read_bytes(), "RC2 differs from kit")
    data = dict(programs=receipt["programs"], build=receipt,
                exports=generate(work / "exports", programs),
                edges={k: check(v) for k, v in programs.items()},
                guards=probe(programs, work), probes={}, mapping={})
    for name in SYSTEMS:
        folder = work / "exports" / name / "B"
        hashes = data["exports"][name]["B"]["files"]
        data["mapping"][name] = inspect(folder, name, hashes)
        if name != "r8":
            data["probes"][name] = crossed(folder, name, hashes)
        print(name, data["mapping"][name]["locations"], flush=True)
    require(identity(build, production=production) == receipt and digest(installed) == data["programs"]["A"],
            "different program after exports")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("build", "installed", "work"):
        parser.add_argument(field, type=Path)
    parser.add_argument("--production", action="store_true")
    args = parser.parse_args()
    data = collect(args.build.resolve(), args.installed.resolve(), args.work.resolve(),
                   production=args.production)
    save(args.work / "outputs.json.gz", data)
