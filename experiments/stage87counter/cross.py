"""Uninstrumented reciprocal simulation-source swaps isolate build sensitivity."""
import argparse
import gzip
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage72 import encode, require
from ..stage74 import digest, fixtures
from ..stage83legacy import read
from . import COMMITS
from .__main__ import fault, sample
from .report import MODES, CORES, baseline, schedule, summary

GROUPS = {
    "original": ("base-base", "test-test"),
    "old_outer": ("base-base", "base-test"),
    "new_outer": ("test-base", "test-test"),
}


def plan():
    names = dict(zip(MODES, GROUPS, strict=True))
    for cpu, i, mode, label in schedule():
        group = names[mode]
        yield cpu, i, group, label, GROUPS[group][label == "test"]


def check(data):
    info, ids = baseline()
    tools = data["tools"]
    require(data["input"] == info and len(tools) == 4 and
            len({r["compiler"] for r in tools.values()}) == 4, "cross inputs")
    for k in COMMITS:
        require(tools[k+"-"+k]["compiler"] == ids[k], "rebuild differs")
        for s in COMMITS:
            t = tools[k+"-"+s]
            require(t["outer"] == COMMITS[k] and t["sim"] == COMMITS[s] and
                    t["files"] == tools[s+"-"+s]["files"], "source swap")
            if s != k:
                require(t["files"] != tools[k+"-"+k]["files"], "same simulator sources")
    require(data["controls"] == {k: dict(index=12289, signal="value", phase="after", kind="sample",
                                        actual=5, expected=4, inputs=dict(clear=0, enable=1, rst=0))
                                 for k in tools}, "fault")
    rows = data["samples"]
    require([(r["core"], r["round"], r["mode"], r["label"], r["exe"]) for r in rows] == list(plan()),
            "invalid order")
    for r in rows:
        m = r["metrics"]
        require(m["first"]+m["tail"] == m["wall"] and min(m["first"], m["tail"], m["cpu"]) > 0
                and m["wait"] >= 0 and "phases" not in m, "measurements")
    return {str(c): {g: summary([r for r in rows if r["core"] == c and r["mode"] == g], g)
                     for g in GROUPS} for c in CORES}


def collect(work, out):
    info, _ = baseline()
    data = dict(input=info, tools=read(work / "cross.json"), controls={}, loads={}, samples=[])
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        cases = fixtures(root, work / "base-base")
        name, case, _, got, full, one = next(cases)
        require(name == "counter" and got == info, "trace")
        for exe, config in data["tools"].items():
            require(digest(work / exe) == config["compiler"], "compiler")
            data["controls"][exe] = fault(root, work / exe, "buffer", case, one, full)
        for cpu, i, group, label, exe in plan():
            if os.sched_getaffinity(0) != {cpu}:
                os.sched_setaffinity(0, {cpu})
            if not data["samples"] or data["samples"][-1]["round"] != i:
                data["loads"][f"{cpu}.{i}"] = os.getloadavg()
            metrics = sample(root, work / exe, "buffer", case, one, full)
            data["samples"].append(dict(core=cpu, round=i, mode=group, label=label, exe=exe, metrics=metrics))
        require(digest(root / "checked.jsonl") == info["checked"] and
                digest(Path(case["top"])) == info["sources"][0][1], "changed trace")
        cases.close()
    result = check(data)
    with out.open("xb") as f:
        f.write(gzip.compress(encode(data), mtime=0))
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("path", type=Path)
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    result = collect(args.path.resolve(), args.out) if args.out else check(read(args.path))
    print(encode(result).decode(), end="")
