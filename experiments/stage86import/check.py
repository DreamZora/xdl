"""Check all three dense workloads and count graph work after rollback."""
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


def count_trials(root):
    expected = json.loads((count.HERE/"counts.json").read_bytes())
    tables = {}
    signal.signal(signal.SIGALRM, timeout)
    for k, path in (("original", None), ("first", count.PATCH),
                    ("session", continuous.HERE/"scoped.patch"), ("imported", PATCH)):
        probe = count.compile_probe(root/k, path is not None, path)
        tables[k] = {}
        for name in SYSTEMS:
            with TemporaryDirectory() as tmp:
                actual = count.record(probe, Path(tmp)/"work", Design(name), repeat=True)
            require(actual["initial"] == expected["systems"][name]["A"]["initial"], "cold build")
            tables[k][name] = actual
    return tables


def verify_counts(tables):
    prior = json.loads((count.HERE/"counts.json").read_bytes())["systems"]
    require(set(tables) == {"original", "first", "session", "imported"}, "missing trial")
    for key, designs in tables.items():
        require(set(designs) == set(SYSTEMS), "missing design")
        for name, rows in designs.items():
            require(set(rows) == {"initial", *STEPS, *("again_"+s for s in STEPS)}, "missing edit")
            for label, row in rows.items():
                step = label.removeprefix("again_")
                base, optimal = (prior[name][k][step] for k in "AB")
                expected = base if key == "original" else optimal
                if key == "session" and label == "again_leaf":
                    # The failed walk discarded the session's optional table.
                    expected = base
                if key == "imported" and name == "r6c" and step.startswith("leaf"):
                    # At the CPU check the later siblings have not been imported yet.
                    markers = base["markers"]
                    boundary = markers.index("?DmaSoc.cpu")
                    expected = dict(base, markers=["+Imm32", *markers[boundary:]])
                require(row == expected, (key, name, label, row))


def verify(data):
    identity = compilers(PATCH)
    require(data["edges"] == dict(json.loads(RESULTS.read_bytes()), compilers=identity),
            "changed lock, graph or diagnostic")
    verify_counts(data["counts"])
    summaries = {}
    for key, oracle in (("fanout", fanout), ("continuous", continuous)):
        summaries[key] = oracle.verify(data[key], identity["candidate"])
        archive = json.loads(gzip.decompress((oracle.HERE/(key+".json.gz")).read_bytes()))
        for case, result in data[key]["cases"].items():
            require(result["replies"] == archive["cases"][case]["replies"], "changed dense graph")
    return summaries


def collect(root, exe, trial):
    root.mkdir(parents=True)
    signal.signal(signal.SIGALRM, timeout)
    with TemporaryDirectory() as tmp:
        edges = run(dict(rc2=exe, candidate=trial), Path(tmp), PATCH)
    data = dict(edges=edges, fanout=fanout.collect(exe, trial), continuous=continuous.collect(exe, trial),
                counts=count_trials(root))
    return json.loads(encoded(data))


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
        require((HERE.parents[1]/"target").resolve() in root.parents, "use a new path under target/")
        data = collect(root, args.compiler.resolve(), binary(args.work.resolve()))
        verify(data)
        (root/"checks.json.gz").write_bytes(gzip.compress(encoded(data), mtime=0))
    else:
        cli.error("provide --compiler, --work and --out or no options")
    print(json.dumps(verify(data), indent=2))
