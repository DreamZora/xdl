"""Repeat the full edit suite and change only the explicit parameter list."""
import argparse
import gzip
import json
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from ..stage72 import require
from ..stage74 import digest, encoded
from ..stage83legacy import read
from ..stage87counter.__main__ import child
from . import edges
from .report import SECOND, tools

SOURCE = """module Params[A:pos=4, B:pos=8](in x:bit, out y:uint[8], out z:uint[8]) {
    drive y=x?A:0
    drive z=x?B:0
}
"""
DEFAULT = dict(A=4, B=8)
BOTH = dict(A=5, B=7)


def requests():
    for args in (None, {}, DEFAULT, DEFAULT, BOTH, BOTH, dict(A=5), dict(A=5), BOTH,
                 dict(A=0), BOTH, dict(A=5, C=7), BOTH, {}, DEFAULT, None, dict(B=7),
                 dict(B=7), BOTH, None):
        req = dict(version=1, top="Params.xdl", sim="inputs")
        if args is not None:
            req["params"] = args
        yield req


def run(programs):
    responses = []
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "Params.xdl").write_text(SOURCE)
        (path / "inputs").write_bytes(encoded(dict(inputs=dict(x=1))))
        for exe in programs.values():
            with child(path, exe, 1) as proc:
                seq = []
                for req in requests():
                    proc.stdin.write(encoded(req))
                    proc.stdin.flush()
                    seq.append(proc.stdout.readline().decode())
                responses.append(seq)
    require(responses[0] == responses[1], "changed parameter reply")
    return responses[0]


def verify(data, *, expected_tools=None):
    ids = tools(SECOND) if expected_tools is None else expected_tools
    require(data["programs"] == {"rc2": ids["base"], "candidate": ids["fast"]}, "program")
    edges.verify(data)
    old = read(edges.OUTPUT)
    for key in ("suites", "replies", "locks"):
        require(data[key] == old[key], "edit regression")
    require(data["source"] == SOURCE and data["requests"] == list(requests()), "stimulus")
    last = None
    for req, raw in zip(requests(), data["arguments"], strict=True):
        reply = json.loads(raw)
        params = DEFAULT | req.get("params", {})
        if "C" in params or not params["A"]:
            d = reply["diagnostic"]
            require(not reply["ok"] and "trace" not in reply and d["code"] == "E_PARAM"
                    and d["primary"]["file"] == "Params.xdl"
                    and d["primary"]["column"] == (8 if "C" in params else 15),
                    "parameter diagnostic")
            continue
        hit = params == last
        expected = dict(version=1, top="Params", ok=True, plan_reused=hit, artifacts={},
                        timing_rebound=not hit, rebuilt=[] if hit else ["Params"],
                        reused=["Params"] if hit else [],
                        trace=[dict(sample=1, before=None, after=dict(y=params["A"], z=params["B"])),
                               dict(engine="interpreter", samples=1, checked=0, status="ok")])
        require(reply == expected, "wrong parameter or plan")
        last = params


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path, nargs="?", default=SECOND / "edges.json.gz")
    cli.add_argument("--programs", nargs=2, type=Path)
    args = cli.parse_args()
    if args.programs:
        if args.archive.exists():
            cli.error("use a new archive for collection")
        signal.signal(signal.SIGALRM, edges.timeout)
        binaries = dict(zip(("rc2", "candidate"), (p.resolve() for p in args.programs), strict=True))
        data = edges.collect(binaries)
        data.update(arguments=run(binaries), source=SOURCE, requests=list(requests()))
        require(data["programs"] == {k: digest(v) for k, v in binaries.items()}, "program changed")
        with args.archive.open("xb") as stream:
            stream.write(gzip.compress(encoded(data), mtime=0))
    verify(read(args.archive))
    print("96 edits x hot/cold x 2 programs, locks and 20 argument changes x 2 programs")
