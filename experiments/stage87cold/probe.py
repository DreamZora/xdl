"""Attribute the first plan with and without a previous source-only request."""
import argparse
import gzip
import json
import os
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

from ..stage72 import encode, require
from ..stage74 import digest, encoded, order
from ..stage83legacy import read
from ..stage87counter.__main__ import child, exchange
from ..stage87mixed import CASES, fields, fixture, sha
from . import HERE
from .build import PHASES

CPU = 14
ROUNDS = 60
LABELS = dict(base="probe", test="decode_probe", repeat="fast_probe")
ROUTES = ("after_source", "direct")


def schedule():
    for i in range(1, ROUNDS+1):
        start = i % len(CASES)
        for name in CASES[start:] + CASES[:start]:
            for label in order(0, i):
                for route in ROUTES if i % 2 else ROUTES[::-1]:
                    yield i, name, LABELS[label], route


def steps(case, route):
    header = fields(case, build=True)
    req = case.request(case.file(2))
    reply = case.gold[2, "interpreter", False]
    if route == "after_source":
        yield "source", case.request(), header
    else:
        require(route == "direct", "unknown route")
        # First request builds *and* simulates. It cannot be a plan hit.
        prefix = fields(case)[:-2]
        require(reply.startswith(prefix + b',"trace":'), "cold header")
        reply = header[:-2] + reply[len(prefix):]
    yield "cold", req, reply
    yield "reuse", req, case.gold[2, "interpreter", True]


def binaries(record):
    builds = read(record / "builds.json")["builds"]
    return {label: builds[label]["compiler"] for label in LABELS.values()}


def collect(build, out, record=HERE):
    os.sched_setaffinity(0, {CPU})
    tools = binaries(record)
    data = dict(cpu=CPU, tools=tools, loads={}, samples=[])
    with TemporaryDirectory() as temp:
        root = Path(temp)
        tasks = {}
        for name in CASES:
            (root / name).mkdir()
            case = fixture(name, root / name)
            for route in ROUTES:
                tasks[name, route] = list(steps(case, route))
        for label, signature in tools.items():
            require(digest(build / label) == signature, "probe changed")
        for i, name, label, route in schedule():
            data["loads"].setdefault(str(i), os.getloadavg())
            timings = {}
            with child(root / name, build / label, 0) as proc:
                for key, req, expected in tasks[name, route]:
                    raw, record = exchange(proc, req, False)
                    require(raw == expected, f"{name} {label} {route} {key}: reply changed")
                    count, times = json.loads(proc.stderr.readline())
                    timings[key] = dict(**record, req=sha(req), response=sha(raw), count=count,
                                        phases=dict(zip(PHASES, times, strict=True)))
            data["samples"].append(dict(round=i, case=name, label=label, route=route,
                                        timings=timings))
        for label, signature in tools.items():
            require(digest(build / label) == signature, "probe changed")
    with out.open("xb") as stream:
        stream.write(gzip.compress(encoded(data), mtime=0))


def verify(data, record):
    require(data["cpu"] == CPU and data["tools"] == binaries(record), "probe identity")
    require(set(data["loads"]) == {str(i) for i in range(1, ROUNDS+1)}
            and all(len(v) == 3 and min(v) >= 0 for v in data["loads"].values()), "load")
    fixtures = {}
    for name in CASES:
        case = fixture(name)
        for route in ROUTES:
            fixtures[name, route] = {k: (sha(req), sha(resp))
                                     for k, req, resp in steps(case, route)}
    for row, pos in zip(data["samples"], schedule(), strict=True):
        require((row["round"], row["case"], row["label"], row["route"]) == pos,
                "probe schedule")
        items = fixtures[row["case"], row["route"]]
        require(row["timings"].keys() == items.keys(), "probe request set")
        for key, (req, response) in items.items():
            t = row["timings"][key]
            require((t["req"], t["response"]) == (req, response), "source or response")
            require(t["count"] == (0 if key == "source" else 2), "observation count")
            pieces = t["phases"]
            require(set(pieces) == set(PHASES)
                    and all(type(n) is int and n >= 0 for n in pieces.values())
                    and t["wall"] == t["first"] + t["tail"] > 0
                    and min(t[k] for k in ("first", "tail", "wait", "cpu")) >= 0,
                    "bad interval")
            for k in ("project", "expand", "model", "decode", "step", "validate", "encode"):
                require((pieces[k] > 0) == (key != "source"), "missing phase " + k)


def summarize(data, record=HERE):
    verify(data, record)
    groups = {}
    for row in data["samples"]:
        for key, t in row["timings"].items():
            group = ".".join([row["case"], row["route"], key, row["label"]])
            phases = t["phases"]
            parts = dict(phases, wall=t["wall"], through_serialize=sum(phases.values())-
                         phases["flush"])
            if key == "source":
                parts["project_and_reply"] = parts.pop("raw")
            groups.setdefault(group, []).append(parts)
    return dict(processes=len(data["samples"]), requests=sum(map(len, groups.values())),
                load1_median=median(load[0] for load in data["loads"].values()),
                median_ns={group: {k: median(r[k] for r in rows) for k in rows[0]}
                           for group, rows in groups.items()})


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path)
    cli.add_argument("samples", type=Path, nargs="?")
    cli.add_argument("--bounded", action="store_true")
    args = cli.parse_args()
    variant = HERE / "bounded" if args.bounded else HERE
    args.samples = args.samples or variant / "probe.json.gz"
    if args.build:
        if args.samples.exists():
            cli.error("use a new archive for collection")
        collect(args.build.resolve(), args.samples, variant)
    print(encode(summarize(read(args.samples), variant)).decode(), end="")
