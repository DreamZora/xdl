"""Replay the three dense shapes and count rebuilt definitions through two edit cycles."""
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
from ..stage86edits import Design, STEPS, SYSTEMS
from ..stage86phases.build import binary
from ..stage86reuse import fanout, count
from ..stage86scoped import continuous
from . import PATCH, HERE


def verify(data, *, patch=PATCH):
    identity = compilers(patch)
    require(data["edges"] == dict(json.loads(RESULTS.read_bytes()), compilers=identity),
            "changed lock, graph or diagnostic")
    prior = json.loads((count.HERE / "counts.json").read_bytes())
    count.verify(prior)
    require(set(data["counts"]) == set(SYSTEMS), "missing system")
    for system, actual in data["counts"].items():
        expected = prior["systems"][system]["B"]
        require(set(actual) == {"initial", *STEPS, *("again_"+s for s in STEPS)}, "missing edit")
        for step, row in actual.items():
            require(row == expected[step.removeprefix("again_")], (system, step, row))
    summaries = {}
    for key, oracle in (("fanout", fanout), ("continuous", continuous)):
        summaries[key] = oracle.verify(data[key], identity["candidate"])
        archive = json.loads(gzip.decompress((oracle.HERE / (key+".json.gz")).read_bytes()))
        for case, result in data[key]["cases"].items():
            require(result["replies"] == archive["cases"][case]["replies"], "changed dense graph")
    return summaries


def collect(root, exe, trial, *, patch=PATCH):
    root.mkdir(parents=True)
    signal.signal(signal.SIGALRM, timeout)
    with TemporaryDirectory() as tmp:
        edges = run(dict(rc2=exe, candidate=trial), Path(tmp), patch)
    data = dict(edges=edges, fanout=fanout.collect(exe, trial), continuous=continuous.collect(exe, trial),
                counts={})
    probe = count.compile_probe(root / "probe", True, patch)
    for name in SYSTEMS:
        with TemporaryDirectory() as tmp:
            data["counts"][name] = count.record(probe, Path(tmp) / "work", Design(name), repeat=True)
    return json.loads(encoded(data))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--work", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if not any(vars(args).values()):
        data = json.loads(gzip.decompress((HERE / "checks.json.gz").read_bytes()))
    elif all(vars(args).values()):
        root = args.out.resolve()
        require((HERE.parents[1] / "target").resolve() in root.parents, "use a new path under target/")
        data = collect(root, args.compiler.resolve(), binary(args.work.resolve()))
        verify(data)
        (root / "checks.json.gz").write_bytes(gzip.compress(encoded(data), mtime=0))
    else:
        cli.error("provide --compiler, --work and --out or no options")
    print(json.dumps(verify(data), indent=2))
