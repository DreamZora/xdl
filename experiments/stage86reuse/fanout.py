"""Measure the transient old and new summaries of a deliberately dense cone."""
import argparse
import gzip
import json
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest
from ..hierarchy_probe.fanout import design
from ..stage74edits.measure import finish, launch, memory, timeout
from ..stage86edits import RC2, sha, wire
from ..stage86edits.measure import exchange
from . import HERE

WIDTHS = (32, 64, 128, 256, 512)
ORDERS = ("ARB", "RBA", "BAR")
STEPS = ("initial", "parent", "loop", "undo", "leaf", "restore", "single")
BASE = dict(version=1, top="Top.xdl", libs=["Leaf.xdl"])


def prepare(folder, width):
    original = design(folder, width)
    leaf = (folder/"Leaf.xum").read_text()
    parent = original.replace("d0=x", "d0=!x")
    loop = original.replace("d0=x", f"d0=u.q{width-1}")
    single = "module Top(in x:bit,out y:bit){drive y=x}"
    tops = (original, parent, loop, parent, parent, parent, single)
    return {k: (t, "\n"+leaf if k == "leaf" else leaf, wire({**BASE, "libs": []} if k == "single" else BASE))
            for k, t in zip(STEPS, tops, strict=True)}


def inputs(project):
    return {k: [sha(t.encode()), sha(leaf.encode()), sha(req)] for k, (t, leaf, req) in project.items()}


def replay(folder, exe, project, replies):
    events = {}
    with launch(exe, folder) as proc:
        for step, (top, leaf, request) in project.items():
            (folder/"Top.xdl").write_text(top)
            (folder/"Leaf.xdl").write_text(leaf)
            raw = exchange(proc, request)
            rss, peak = memory(proc)
            require(replies.setdefault(step, raw.decode()) == raw.decode(), "changed response")
            events[step] = [rss, peak]
        finish(proc, "loop" in project)
    return events


def collect(original, trial):
    tools = dict(A=original, R=original, B=trial)
    data = dict(programs={k: digest(exe) for k, exe in tools.items()}, cases={})
    prior = signal.signal(signal.SIGALRM, timeout)
    try:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for n in WIDTHS:
                project = prepare(folder, n)
                rows, replies = [], {}
                for order in ORDERS:
                    for k in order:
                        rows.append(dict(label=k, samples=replay(folder, tools[k], project, replies)))
                data["cases"][str(n)] = dict(inputs=inputs(project), replies=replies, runs=rows)
    finally:
        signal.signal(signal.SIGALRM, prior)
    return data


def verify(data, trial=None):
    import re

    trial = trial or json.loads((HERE/"build.json").read_bytes())["compiler"]
    require(data["programs"] == dict(A=RC2, R=RC2, B=trial), "wrong build")
    require(set(data["cases"]) == set(map(str, WIDTHS)), "missing shape")
    result = {}
    for n in WIDTHS:
        case = data["cases"][str(n)]
        with TemporaryDirectory() as tmp:
            require(case["inputs"] == inputs(prepare(Path(tmp), n)), "wrong inputs")
        require(set(case["replies"]) == set(STEPS), "missing step")
        for step, raw in case["replies"].items():
            reply = json.loads(raw)
            if step == "loop":
                d = reply["diagnostic"]
                path = list(map(int, re.findall(r"Top\.u\.a(\d+) ", d["message"])))
                require(not reply["ok"] and d["code"] == "E_COMB_LOOP" and
                        f"Top.u.q{n-1} " in d["message"] and "Top.u.d0 " in d["message"]
                        and path == list(range(n-1, -1, -1)), "incomplete cycle")
                continue
            rebuilt = {"parent": ["Top"], "single": ["Top"], "undo": []}.get(step, ["Leaf", "Top"])
            reused = {"parent": ["Leaf"], "undo": ["Leaf", "Top"]}.get(step, [])
            require(reply == dict(artifacts={}, ok=True, plan_reused=False, rebuilt=rebuilt, reused=reused,
                                  timing_rebound=bool(rebuilt), top="Top", version=1), "wrong reuse")
        require([x["label"] for x in case["runs"]] == [k for order in ORDERS for k in order], "wrong order")
        for row in case["runs"]:
            samples = row["samples"]
            require(set(samples) == set(STEPS), "missing memory sample")
            for rss, peak in samples.values():
                require(type(peak) is int and type(rss) is int and peak >= rss > 0, "bad memory")
        by_step = {s: {k: max(r["samples"][s][1] for r in case["runs"] if r["label"] == k)
                       for k in "ARB"} for s in STEPS}
        peak = {k: max(x[k] for x in by_step.values()) for k in "ARB"}
        result[n] = dict(by_step=by_step, peak=peak, risk=10*peak["B"] > 11*max(peak["A"], peak["R"]))
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--trial", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    if not any(vars(args).values()):
        data = json.loads(gzip.decompress((HERE/"fanout.json.gz").read_bytes()))
    elif all(vars(args).values()):
        data = collect(args.compiler.resolve(), args.trial.resolve())
        verify(data)
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(wire(data), mtime=0))
    else:
        cli.error("provide all three options to measure, none to check")
    print(json.dumps(verify(data), indent=2))
