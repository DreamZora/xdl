"""Compare installed standard libraries against the release component matrix."""
import argparse
import json
from pathlib import Path

from xumi_tools.coverage import require
from . import HERE, ROOT, digest, files, resources
from .boundaries import check


def verify(compiler, kit):
    binary = digest(compiler)
    expected = HERE / "catalog.json"
    limits = HERE / "boundaries.json"
    require(resources(compiler, kit) == json.loads(expected.read_bytes()), "changed component matrix")
    require(check(compiler, kit / "stdlib") == json.loads(limits.read_bytes()), "boundary drift")
    files(kit)
    require(binary == digest(compiler), "compiler changed")
    return dict(compiler=binary, catalog=digest(expected), boundaries=digest(limits))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--kit", type=Path, default=ROOT, help="root containing stdlib/")
    args = parser.parse_args()
    print(json.dumps(verify(args.compiler.resolve(strict=True), args.kit.resolve(strict=True)), indent=2))
