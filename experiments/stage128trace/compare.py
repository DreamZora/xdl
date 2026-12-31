"""Optional host-side regression: reuse the independent public exercises and old graph."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage27 import fixture
from experiments.stage32 import relay, inject
from xumi_tools.trace import Graph


def call(exe, *args, status=0):
    proc = subprocess.run([exe, *args], capture_output=True, text=True, timeout=60)
    if proc.returncode != status:
        raise RuntimeError((args, proc.returncode, proc.stderr, proc.stdout[:500]))
    return json.loads(proc.stdout)


def inputs(spec):
    return [spec["top"], *(arg for lib in spec["libs"] for arg in ("--lib", lib))]


def patches(changes):
    return [arg for src, draft in changes.items() for arg in ("--replace", f"{src}={draft}")]


def verify(report, name, expected):
    old, new = report["simulation"], report["candidate"]
    totals = old["samples"], old["observations"], old["differences"]
    if totals != expected or new["differences"] or new["observations"] != old["observations"]:
        raise ValueError((name, totals, new))
    print(name, *totals, "->", new["differences"])


def public(exe, root, name, expected):
    spec, changes = fixture(root, name)
    design = inputs(spec)
    args = ["assist", *design, "--sim", spec["sim"]]
    report = call(exe, *args, *patches(changes))
    verify(report, name, expected)
    first = report["simulation"]["first"]
    query = {key: first[key] for key in ("sample", "phase", "expected", "actual")}
    query["path"] = first["signal"]
    flags = [arg for key, value in query.items() for arg in ("--" + key, str(value))]
    actual = call(exe, "trace", *design, "--json", *flags)
    reference = Graph(call(exe, *design, "--emit", "ir")).trace(**query)
    if actual != reference:
        raise ValueError(f"{name}: native trace differs from the earlier static graph")
    if name == "last":
        file = root / "Cursor.xum"
        partial = call(exe, *args, *patches({file: changes[file]}), status=1)["candidate"]
        if partial["introduced"]["count"] != 14 or partial["resolved"]["count"] != 92:
            raise ValueError(partial)


def events(exe, root):
    spec, faults = relay(root)
    args = ["assist", *inputs(spec), "--events", spec["events"], *patches(inject(root, faults))]
    for phase, event in (("before", 62), ("after", 65)):
        report = call(exe, *args, "--path", "total", "--sample", "65", "--phase", phase)
        first = next(r for r in report["query"]["rows"] if r["path"] == "Relay.sink.sum")
        if first["update"]["event"] != event or first["domain"]["clock"] != "clk_dst":
            raise ValueError(first)
    report = call(exe, *args, "--path", "data_out", "--sample", "62")
    verify(report, "Relay", (1278, 10224, 5921))
    query = report["query"]
    writes = [r for r in query["rows"] if r["path"] == "Relay.queue.data_in"]
    if "memory" not in query["stopped"] or not writes or any(r["event"] is not None for r in writes):
        raise ValueError("a possible write must not carry an invented timestamp")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    binary = parser.parse_args().exe.resolve(strict=True)
    for case, counts in {"mask": (64, 256, 8), "bus": (32, 315, 101),
                         "sign": (14, 28, 17), "last": (32, 252, 92)}.items():
        with TemporaryDirectory() as work:
            public(binary, Path(work), case, counts)
    with TemporaryDirectory() as work:
        events(binary, Path(work))
