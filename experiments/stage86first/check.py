"""Run the frozen construction, dense-graph, eviction, recovery and lock workloads."""
import argparse
import gzip
import json
from pathlib import Path
from xumi_tools.coverage import require
from xumi_tools.project import encoded
from ..stage86session.check import collect, verify
from . import HERE, PATCH
from .build import confirm


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "work", "out"):
        cli.add_argument("--" + key, type=Path)
    args = cli.parse_args()
    if all(vars(args).values()):
        root = args.out.resolve()
        require((HERE.parents[1] / "target").resolve() in root.parents, "use a new path under target/")
        data = collect(args.compiler.resolve(), args.work.resolve(), root, patch=PATCH, validate=confirm)
        (root / "checks.json.gz").write_bytes(gzip.compress(encoded(data), mtime=0))
    elif not any(vars(args).values()):
        data = json.loads(gzip.decompress((HERE / "checks.json.gz").read_bytes()))
    else:
        cli.error("specify compiler, work and out together")
    print(json.dumps(verify(data, patch=PATCH), indent=2))
