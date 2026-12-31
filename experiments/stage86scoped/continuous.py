"""Separate crash-free replacements from recovery after a failed walk."""
import argparse
import gzip
import json
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..stage74edits.measure import timeout
from ..stage86edits import RC2, wire
from ..stage86reuse.fanout import WIDTHS, ORDERS, prepare, inputs, replay
from . import HERE

MODES = ("source", "parameter")
STEPS = ("initial", "parent", "leaf", "restore", "single")


def snapshots(folder, width, mode):
    base = prepare(folder, width)
    result = {}
    for step in STEPS:
        top, leaf, request = base[step]
        if mode == "parameter":
            # Keep the entire leaf byte-identical and vary only the
            # specialization at the call site. P is deliberately unused.
            top = top.replace("u=Leaf(", f"u=Leaf[P={2 if step == 'leaf' else 1}](")
            leaf = base["initial"][1].replace("module Leaf(", "module Leaf[P: pos = 1](")
        result[step] = top, leaf, request
    return result


def collect(original, trial):
    tools = dict(A=original, R=original, B=trial)
    data = dict(programs={k: digest(exe) for k, exe in tools.items()}, cases={})
    prior = signal.signal(signal.SIGALRM, timeout)
    try:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for mode in MODES:
                for width in WIDTHS:
                    project = snapshots(folder, width, mode)
                    replies = {}
                    runs = [dict(label=k, samples=replay(folder, tools[k], project, replies))
                            for order in ORDERS for k in order]
                    data["cases"][f"{mode}/{width}"] = dict(inputs=inputs(project), replies=replies, runs=runs)
    finally:
        signal.signal(signal.SIGALRM, prior)
    return data


def verify(data, trial):
    require(data["programs"] == dict(A=RC2, R=RC2, B=trial), "wrong build")
    require(set(data["cases"]) == {f"{m}/{n}" for m in MODES for n in WIDTHS}, "missing shape")
    result = {}
    for key, row in data["cases"].items():
        mode, width = key.split("/")
        with TemporaryDirectory() as tmp:
            require(row["inputs"] == inputs(snapshots(Path(tmp), int(width), mode)), "wrong sources")
        require(set(row["replies"]) == set(STEPS), "missing reply")
        for step in STEPS:
            suffix = ("$P$2" if step == "leaf" else "$P$1") if mode == "parameter" else ""
            rebuilt = ["Top"] if step in ("parent", "single") else ["Leaf"+suffix, "Top"]
            reused = ["Leaf"+suffix] if step == "parent" else []
            require(json.loads(row["replies"][step]) ==
                    dict(version=1, ok=True, top="Top", artifacts={}, plan_reused=False, timing_rebound=True,
                         rebuilt=rebuilt, reused=reused), "wrong specialization")
        require([x["label"] for x in row["runs"]] == [k for order in ORDERS for k in order], "incomplete runs")
        for run in row["runs"]:
            require(set(run["samples"]) == set(STEPS) and
                    all(type(peak) is int and type(rss) is int and peak >= rss > 0
                        for rss, peak in run["samples"].values()), "missing memory sample")
        peak = {k: max(x["samples"][s][1] for x in row["runs"] if x["label"] == k for s in STEPS)
                for k in "ARB"}
        result[key] = dict(peak=peak, risk=10*peak["B"] > 11*max(peak["A"], peak["R"]))
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--trial", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    trial = json.loads((HERE/"build.json").read_bytes())["compiler"]
    if not any(vars(args).values()):
        data = json.loads(gzip.decompress((HERE/"continuous.json.gz").read_bytes()))
    elif all(vars(args).values()):
        data = collect(args.compiler.resolve(), args.trial.resolve())
        verify(data, trial)
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(wire(data), mtime=0))
    else:
        cli.error("provide all options or none")
    print(json.dumps(verify(data, trial), indent=2))
