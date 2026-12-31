"""Repeat cycle, lock, construction and dense-graph tests with the scoped cache."""
import argparse
import gzip
import json
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from ..stage74edits.measure import timeout
from ..stage86edges.__main__ import run, compilers, RESULTS
from ..stage86phases.build import binary
from ..stage86reuse import count, fanout
from . import PATCH, HERE


def verify(data):
    reference = json.loads(RESULTS.read_bytes())
    old = json.loads(gzip.decompress((fanout.HERE/"fanout.json.gz").read_bytes()))
    identity = compilers(PATCH)
    require(data["edges"] == dict(reference, compilers=identity), "changed edge or lock")
    first = json.loads((count.HERE/"counts.json").read_bytes())
    require(data["counts"] == dict(first, patch=json.loads((HERE/"build.json").read_bytes())["patch"]),
            "changed counts")
    count.verify(data["counts"], PATCH)
    summary = fanout.verify(data["fanout"], identity["candidate"])
    for key, case in data["fanout"]["cases"].items():
        require(old["cases"][key]["replies"] == case["replies"], "changed dense graph")
    return summary


def collect(exe, work, root):
    root.mkdir(parents=True)
    trial = binary(work)
    with TemporaryDirectory() as tmp:
        signal.signal(signal.SIGALRM, timeout)
        edges = run(dict(rc2=exe, candidate=trial), Path(tmp), PATCH)
    peaks = fanout.collect(exe, trial)
    probes = {k: count.compile_probe(root/k, k == "B", PATCH) for k in "AB"}
    return dict(edges=json.loads(encoded(edges)), fanout=peaks, counts=count.run(probes, PATCH))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--work", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if not any(vars(args).values()):
        data = json.loads(gzip.decompress((HERE/"checks.json.gz").read_bytes()))
    elif all(vars(args).values()):
        root = args.out.resolve()
        require((HERE.parents[1]/"target").resolve() in root.parents, "use a fresh directory under target/")
        data = collect(args.compiler.resolve(), args.work.resolve(), root)
        verify(data)
        (root/"checks.json.gz").write_bytes(gzip.compress(encoded(data), mtime=0))
    else:
        cli.error("provide --compiler, --work and --out or no options to verify")
    print(json.dumps(verify(data), indent=2))
