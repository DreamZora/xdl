"""Recompute hot and cold replies, instrumented dispatch and per-position memory changes."""
import argparse
from collections import Counter
import json
from pathlib import Path

from ..stage72 import encode, require
from ..stage83legacy import read
from ..stage87decode import STATIC
from . import HERE, ROUNDS, STEPS, hashes, packet, schedule

PROBES = {
    "86e": ("stage86session", "9326c9a4f1fb7e1b936d8bb9de008d5e48269372b42a8f4857f2f587dca0edb3",
            "90f79034a27a7973f05b82597132e142e3b4e2a4617a83002fce81d941ca7e38"),
    "86f": ("stage86first", "9b74b709e317999c058bdb9099d209fc3471af47566eaca8fdc58b5e29cbb455",
            "93f74140512780ca9d2ac6a4ef7743838679eb260de38373135c7dab76539792"),
}
PROGRAMS = ("rc2", *PROBES)


def identity(name, data):
    require(name == data["name"], "program order")
    if name == "rc2":
        require(data["compiler"] == STATIC and "probe" not in data and "markers" not in data,
                "wrong baseline")
    else:
        stage, probe, code = PROBES[name]
        build = read(HERE.parent / stage / "build.json")
        require(data["compiler"] == build["compiler"] and
                data["probe"] == dict(baseline=build["compiler"], probe=probe, instrumented=code,
                                      source=build["changed"]["src/project.rs"]), "wrong probe")


def trend(samples, *, split=False):
    seen = set()
    metrics = ("private", "pss", "rss", "peak", "fds")
    for (i, step), row in zip(schedule(), samples, strict=True):
        require(row["cycle"] == i and row["step"] == step.name, "changed request order")
        m = row["memory"]
        require(all(type(m[k]) is int and m[k] > 0 for k in (*metrics, "pid", "start"))
                and m["private"] <= m["pss"] <= m["rss"], "memory shape")
        if split:
            require(all(type(m[k]) is int and m[k] >= 0 for k in ("clean", "dirty"))
                    and m["clean"]+m["dirty"] == m["private"], "private pages")
        seen.add((m["pid"], m["start"]))
    require(len(seen) == 1, "restarted session")
    changes, risks = {}, []
    for step in STEPS:
        series = [r["memory"] for r in samples if r["step"] == step.name]
        baseline, end = series[10], series[-1]
        change = end["private"] - baseline["private"]
        if change*10 > baseline["private"] or end["fds"] > baseline["fds"]:
            risks.append(step.name)
        late = [m["private"] for m in series[50:]]
        changes[step.name] = dict(first=series[0]["private"], after11=baseline["private"],
                                  last=end["private"], after51=[min(late), max(late)],
                                  growth_pct=100*change/baseline["private"])
    late = [r["memory"]["private"] for r in samples if r["cycle"] >= 51]
    return dict(risks=risks, changes=changes, after51=[min(late), max(late)],
                min_private=min(r["memory"]["private"] for r in samples),
                max_kib={k: max(r["memory"][k] for r in samples) for k in metrics[:-1]},
                fds=sorted({r["memory"]["fds"] for r in samples}))


def audit(records, isolated):
    require(set(records) == set(isolated) == set(PROGRAMS), "suite")
    report = {}
    for name in PROGRAMS:
        data, extra = records[name], isolated[name]
        identity(name, data)
        require(extra["compiler"] == data["compiler"] and extra["copy"] != extra["source"],
                "wrong isolated executable")
        report[name] = dict(paired=trend(data["samples"]), isolated=trend(extra["samples"], split=True))
        if name in PROBES:
            require(len(data["markers"]) == len(data["samples"]), "missing markers")
    counts = Counter()
    branches = Counter()
    matched = 0
    for index, (i, step) in enumerate(schedule()):
        req, files, hot, cold = packet(i, step)
        gold = hashes(req, files, hot, cold)
        for name in PROGRAMS:
            data, extra = records[name], isolated[name]
            require(data["samples"][index]["hashes"] == gold and
                    extra["samples"][index]["reply"] == gold[2], "wrong input or reply")
            if name in PROBES:
                require(data["markers"][index] == [step.branch, gold[2]], "wrong dispatch")
        branches[step.branch] += 1
        reply = json.loads(hot)
        if step.fault:
            counts[reply["diagnostic"]["code"]] += 1
            matched += len(reply.get("trace", []))
        elif step.source_only:
            counts["source"] += 1
        else:
            counts["plan_hit" if reply["plan_reused"] else "new_plan"] += 1
            matched += len(reply["trace"])-1
    return dict(rounds=ROUNDS, requests=sum(counts.values()), outcomes=counts, observed=matched,
                dispatch=branches, programs=report)


def review(folder):
    return audit({name: read(folder / f"{name}.json.gz") for name in PROGRAMS},
                 read(folder / "isolated.json.gz"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", nargs="?", type=Path, default=HERE)
    print(encode(review(cli.parse_args().folder)).decode(), end="")
