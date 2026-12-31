"""Force both a cumulative eviction and a parent whose large child was evicted."""
import argparse
import gzip
import json
from pathlib import Path
import re
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ..hierarchy_probe.fanout import design
from ..stage74edits.measure import finish, launch, timeout
from ..stage86edges.__main__ import compilers
from ..stage86edits import sha, wire
from ..stage86edits.measure import exchange
from ..stage86late.__main__ import read_markers
from . import PATCH, HERE

WIDTHS = (8, 32, 64)
STEPS = ("initial", "change", "left", "right", "restore", "swap", "left_swap", "right_swap", "back")
REQUEST = wire(dict(version=1, top="Top.xdl", libs=["Leaf.xdl", "Bridge.xdl"]))


def sources(folder, width):
    design(folder, width)
    leaf = (folder / "Leaf.xum").read_text().replace("module Leaf(", "module Leaf[P: pos=1](")
    args = ", ".join(f"d{i}=x" if i == 0 else f"d{i}=0" for i in range(width))
    bridge = f"module Bridge[P: pos=1](in x:bit,out y:bit){{inst u=Leaf[P=P]({args}) drive y=u.q{width-1}}}"
    (folder / "Leaf.xdl").write_text(leaf)
    (folder / "Bridge.xdl").write_text(bridge)
    tops = {}
    for step in STEPS:
        p, q = (2, 1) if "swap" in step else (1, 2)
        left = "a.y" if step.startswith("left") else "x"
        right = "b.y" if step.startswith("right") else "x"
        invert = "" if step in ("initial", "back") else "!"
        tops[step] = (f"module Top(in x:bit,out y:bit){{let z=a.y ^ b.y "
                      f"inst a=Bridge[P={p}](x={left}) inst b=Bridge[P={q}](x={right}) drive y={invert}z}}")
    return tops, sha(wire([leaf, bridge, tops, REQUEST.decode()]))


def replay(folder, binary, tops, debug=False):
    result = {}
    with launch(binary, folder) as proc:
        for step, source in tops.items():
            (folder / "Top.xdl").write_text(source)
            raw = exchange(proc, REQUEST)
            markers = read_markers(proc) if debug else []
            result[step] = dict(raw=raw.decode(), markers=markers)
        finish(proc, True)
    return result


def collect(tools, probe):
    identity = compilers(PATCH)
    require({k: digest(p) for k, p in tools.items()} == identity, "unexpected compiler")
    marks = json.loads(gzip.decompress((HERE.parent / "stage86rollback/responses.json.gz").read_bytes()))
    for path, expected in marks["inputs"]["sources"]["bounded"].items():
        require(digest(probe.parents[2] / path) == expected, "unexpected probe sources")
    prior = signal.signal(signal.SIGALRM, timeout)
    cases = {}
    try:
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for width in WIDTHS:
                tops, inputs = sources(folder, width)
                rows = replay(folder, probe, tops, True)
                for exe in tools.values():
                    expected = replay(folder, exe, tops)
                    require(all(expected[k]["raw"] == rows[k]["raw"] for k in STEPS), "V1 mismatch")
                cases[str(width)] = dict(inputs=inputs, rows=rows)
    finally:
        signal.signal(signal.SIGALRM, prior)
    return dict(programs=identity, cases=cases)


def verify(data):
    require(data["programs"] == compilers(PATCH) and set(data["cases"]) == set(map(str, WIDTHS)),
            "compiler or width mismatch")
    for n in WIDTHS:
        case = data["cases"][str(n)]
        with TemporaryDirectory() as tmp:
            require(case["inputs"] == sources(Path(tmp), n)[1], "unexpected input")
        require(set(case["rows"]) == set(STEPS), "missing edit")
        retained = []
        for step in STEPS:
            row = case["rows"][step]
            reply = json.loads(row["raw"])
            order = (2, 1) if "swap" in step else (1, 2)
            groups = [[f"Leaf$P${p}", f"Bridge$P${p}"] for p in order]
            names = groups[0] + groups[1]
            markers = ["+" + key for group in reversed(groups) for key in group if key not in retained]
            require(row["markers"] == ([] if step == "restore" else [*markers, "?Top"]),
                    (n, step, "incorrect summary closure"))
            if step.startswith(("left", "right")):
                diag = reply["diagnostic"]
                inst = "a" if step.startswith("left") else "b"
                chain = re.findall(rf"Top\.{inst}\.u\.a(\d+) ", diag["message"])
                require(not reply["ok"] and diag["code"] == "E_COMB_LOOP" and
                        diag["primary"]["file"] == "Top.xdl" and diag["secondary"]["file"] == "Bridge.xdl"
                        and list(map(int, chain)) == list(range(n-1, -1, -1))
                        and f"Top.{inst}.u.d0 " in diag["message"]
                        and f"Top.{inst}.u.q{n-1} " in diag["message"], "incomplete route")
                continue
            rebuilt = {"initial": [*names, "Top"], "restore": []}.get(step, ["Top"])
            reused = {"initial": [], "restore": [*names, "Top"]}.get(step, names)
            require(reply == dict(version=1, ok=True, artifacts={}, top="Top", plan_reused=False,
                                  rebuilt=rebuilt, reused=reused, timing_rebound=bool(rebuilt)), "wrong imports")
            # Respect postorder admission after a swap. No failed edit may advance it.
            retained = {8: names, 32: groups[0], 64: []}[n]


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "candidate", "probe", "out"):
        cli.add_argument("--" + name, type=Path)
    args = cli.parse_args()
    if not any(vars(args).values()):
        verify(json.loads(gzip.decompress((HERE / "budget.json.gz").read_bytes())))
    elif all(vars(args).values()):
        data = collect(dict(rc2=args.compiler.resolve(), candidate=args.candidate.resolve()), args.probe.resolve())
        verify(data)
        with args.out.open("xb") as stream:
            stream.write(gzip.compress(encoded(data), mtime=0))
    else:
        cli.error("supply all parameters or none")
    print("Verified both, one and zero retained subtrees across faults and import-order changes.")
