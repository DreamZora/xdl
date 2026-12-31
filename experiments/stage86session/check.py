"""Run the frozen construction, dense-graph, eviction, recovery and lock workloads."""
import argparse
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from ..stage86bounded import budget, check
from ..stage86phases.build import binary
from . import HERE, PATCH
from .build import confirm


def verify(data, *, patch=PATCH):
    results = check.verify(data["regular"], patch=patch)
    require(all(not item["risk"] for series in results.values() for item in series.values()),
            "dense graph memory regression")
    reference = json.loads(gzip.decompress((budget.HERE / "budget.json.gz").read_bytes()))
    budget.verify(reference)
    require(data["eviction"] == reference["cases"], "changed admission, cycle or probe result")
    return results


def collect(exe, root, out, *, patch=PATCH, validate=confirm):
    validate(root)
    trial = binary(root)
    regular = check.collect(out, exe, trial, patch=patch)
    eviction = {}
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for width in budget.WIDTHS:
            tops, inputs = budget.sources(folder, width)
            rows = budget.replay(folder, out / "probe/target/debug/xdl", tops, True)
            for tool in (exe, trial):
                expected = budget.replay(folder, tool, tops)
                require(all(rows[k]["raw"] == expected[k]["raw"] for k in budget.STEPS), "V1 mismatch")
            eviction[str(width)] = dict(inputs=inputs, rows=rows)
    validate(root)
    return dict(regular=regular, eviction=eviction)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "work", "out"):
        cli.add_argument("--" + key, type=Path)
    args = cli.parse_args()
    if all(vars(args).values()):
        root = args.out.resolve()
        require((HERE.parents[1] / "target").resolve() in root.parents, "use a new path under target/")
        data = collect(args.compiler.resolve(), args.work.resolve(), root)
        (root / "checks.json.gz").write_bytes(gzip.compress(encoded(data), mtime=0))
    elif not any(vars(args).values()):
        data = json.loads(gzip.decompress((HERE / "checks.json.gz").read_bytes()))
    else:
        cli.error("specify compiler, work and out together")
    print(json.dumps(verify(data), indent=2))
