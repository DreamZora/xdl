"""Replay the 86c controls plus exact-content binding, budget and mode changes."""
import argparse
from contextlib import ExitStack
from dataclasses import dataclass
import gzip
from hashlib import sha256
from pathlib import Path
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import decode, require
from xumi_tools.project import digest, encoded
from ..stage74edits.measure import finish, launch, timeout
from ..stage86edges import fingerprint, write
from ..stage86edges.__main__ import RESULTS
from ..stage86edges.cases import schedule
from ..stage86edges.locks import exercise
from ..stage86edges.verify import check_pair
from ..stage86edits import RC2, sha, wire
from ..stage86edits.measure import exchange
from ..stage86late import ARCHIVE as LATE, Layer, schedule as late

OUTPUT = Path(__file__).with_name("edges.json.gz")
CROSS = """import a.cells as A
import b.cells as B
module Cross[N:pos=1](in x:bit,out y:bit,out z:bit){
    inst aa=A.Gate[K=1](d=x)
    inst ab=A.Gate[K=N](d=aa.q)
    inst bb=B.Gate[K=1](d=ab.q)
    drive y=aa.q
    drive z=bb.q
}
"""
INDEX = 'library Cells { export Gate from "Gate.xdl" }\n'
GATE = """module Gate[K:pos=1](in d:bit,out q:bit){
    for i in 22000 {}
    drive q= d
}
"""
FILES = {"Cross.xdl": CROSS, "d/index.xdl": INDEX, "i/index.xdl": INDEX,
         "Mirror.xdl": "module Mirror[N:pos=1](in x:bit,out y:bit,out z:bit){drive y=x drive z=x}\n",
         "d/Gate.xdl": GATE, "i/Gate.xdl": GATE.replace("= d", "=!d"),
         "steps": '{"inputs":{"x":0}}\n{"inputs":{"x":1}}\n'}
BASE = dict(version=1, top="Cross.xdl", libs=["Mirror.xdl"], params={"N": 1},
            libraries={"a.cells": "d/index.xdl", "b.cells": "i/index.xdl"},
            emit=["source-graph", "signature", "sv", "map"])
SIM = dict(BASE, sim="steps")
SWAP = dict(SIM, libraries={"a.cells": "i/index.xdl", "b.cells": "d/index.xdl"})
FULL = ("a$cells$$Gate$K$1", "b$cells$$Gate$K$1", "Cross")


@dataclass
class Case:
    name: str
    rebuilt: tuple = ()
    flips: tuple = (0, 1)  # Output inversions relative to x, after both A instances and B.
    hit: bool = False
    request: dict | None = None
    files: dict | None = None
    error: tuple = ()

    def __post_init__(self):
        self.request = self.request or SIM
        self.files = self.files or FILES

    def check(self, hot, cold):
        if self.error:
            diagnostic = hot["diagnostic"]
            loc = diagnostic["primary"]
            require(not hot["ok"] and hot == cold and
                    (diagnostic["code"], diagnostic["instance"], loc["file"],
                     loc["line"], loc["column"]) == self.error, self.name)
            if self.error[0] == "E_VECTOR":
                require(diagnostic["event"] == dict(kind="sample", index=2) and
                        hot["trace"] == [dict(sample=1, before=None, after=dict(y=0, z=1))],
                        "wrong stimulus prefix")
            else:
                require("trace" not in hot, "execution after failed build")
            return
        top = "Mirror" if self.request["top"] == "Mirror.xdl" else "Cross"
        order = FULL if top == "Cross" else ("Mirror",)
        out = cold["artifacts"]
        graph = out["source-graph"]
        require({item["path"]: item["sha256"] for item in graph["files"]} ==
                {k: sha(v.encode()) for k, v in self.files.items() if k.endswith(".xdl")}
                and {b["key"]: b["path"] for b in graph["bindings"]} == self.request["libraries"],
                ("source or library", self.name))
        paths = {top: top}
        if top == "Cross":
            paths.update({"Cross.aa": FULL[0], "Cross.ab": FULL[0], "Cross.bb": FULL[1]})
        require(set(out) == set(BASE["emit"]) and out["map"]["paths"] == paths and
                out["signature"]["parameters"] == {"N": 1}, ("specializations", self.name))
        want = dict(version=1, top=top, ok=True, artifacts=out, timing_rebound=True,
                    rebuilt=list(order), reused=[], plan_reused=False)
        if "events" in self.request or "sim" in self.request:
            event = "events" in self.request
            key = "events" if event else "samples"
            a, b = self.flips
            want["trace"] = [dict(after=dict(y=x ^ a, z=x ^ b),
                                  **(dict(event=i) if event else dict(sample=i, before=None)))
                             for i, x in enumerate((0, 1), 1)]
            want["trace"].append(dict(checked=0, engine="interpreter", status="ok", **{key: 2}))
        require(encoded(cold) == encoded(want), ("wrong cold result", self.name))
        want.update(timing_rebound=bool(self.rebuilt), rebuilt=list(self.rebuilt),
                    reused=[n for n in order if n not in self.rebuilt], plan_reused=self.hit)
        require(encoded(hot) == encoded(want), ("wrong hot result", self.name))


def cross():
    yield Case("compile", FULL, request=BASE)
    yield Case("first_steps")
    yield Case("repeat_steps", hit=True)
    events = dict(BASE, events="steps")
    yield Case("first_events", request=events)
    yield Case("repeat_events", request=events, hit=True)
    yield Case("back_to_steps", hit=True)
    yield Case("vector", files=FILES | {"steps": FILES["steps"].replace('"x":1', '"x":-1')},
               error=("E_VECTOR", "Cross", "Cross.xdl", 3, 8))
    yield Case("repaired_steps", hit=True)
    yield Case("swapped", FULL, (1, 0), request=SWAP)
    yield Case("repeat_swapped", flips=(1, 0), request=SWAP, hit=True)
    yield Case("budget", request=dict(SWAP, params={"N": 2}),
               error=("E_LIMIT", "Cross.bb", "d/Gate.xdl", 1, 8))
    yield Case("restored", flips=(1, 0), request=SWAP, hit=True)
    yield Case("original_keys", FULL)
    yield Case("new_parameter", request=dict(SIM, params={"N": 1, "P": 1}),
               error=("E_PARAM", "Cross", "Cross.xdl", 3, 8))
    yield Case("new_source", request=dict(SIM, libs=["Mirror.xdl", "Shadow.xdl"]),
               files=FILES | {"Shadow.xdl": FILES["Mirror.xdl"]},
               error=("E_MODULE", None, "Shadow.xdl", 1, 8))
    yield Case("duplicate", request=dict(SIM, libraries=dict.fromkeys(BASE["libraries"], "d/index.xdl")),
               error=("E_LIBRARY", None, "Cross.xdl", 2, 8))
    hidden = FILES | {"d/index.xdl": 'library Cells { private Gate from "Gate.xdl" export Aux from "Aux.xdl" }\n',
                      "d/Aux.xdl": "module Aux(in d:bit,out q:bit){drive q=d}\n"}
    yield Case("private", files=hidden, error=("E_VISIBILITY", "Cross.aa", "Cross.xdl", 4, 13))
    yield Case("visible", hit=True)
    yield Case("changed_gate", (FULL[0], "Cross"), (1, 1), files=FILES | {"d/Gate.xdl": FILES["i/Gate.xdl"]})
    yield Case("gate_back", (FULL[0], "Cross"))
    moved = dict(FILES)
    moved["Moved.xdl"] = moved.pop("Cross.xdl")
    yield Case("renamed", ("Cross",), request=dict(SIM, top="Moved.xdl"), files=moved)
    yield Case("name_back", ("Cross",))
    mirror = dict(SIM, top="Mirror.xdl", libs=["Cross.xdl"])
    yield Case("other_root", ("Mirror",), (0, 0), request=mirror)
    yield Case("repeat_other", flips=(0, 0), request=mirror, hit=True)
    yield Case("return", FULL)
    yield Case("again", hit=True)


def sequences():
    return dict(edges=list(schedule()), late=[s for s, _, _ in late()], cross=list(cross()),
                direct=[Case("first", FULL), Case("second", hit=True),
                        Case("invalid", request=dict(SIM, params={"N": 2}),
                             error=("E_LIMIT", "Cross.bb", "i/Gate.xdl", 1, 8)),
                        Case("repaired", hit=True)])


def validate(data):
    expected = decode(OUTPUT.with_name("builds.json").read_bytes())["builds"]["fast"]["compiler"]
    require(data["programs"] == {"rc2": RC2, "candidate": expected} and expected != RC2,
            "wrong programs")
    verify(data)


def verify(data):
    legacy = decode(RESULTS.read_bytes())
    late_rows = decode(gzip.decompress(LATE.read_bytes()))["rows"]
    require(data["locks"] == legacy["locks"], "changed lock behavior")
    replies, used = data["replies"], set()
    require(all(text.count("\n") == 1 and text.endswith("\n") and sha(text.encode()) == digest
                for digest, text in replies.items()), "changed response frame")
    suites = sequences()
    require(data["suites"].keys() == suites.keys(), "wrong suites")
    for key, steps in suites.items():
        streams = (sha256(), sha256())
        for i, (step, row) in enumerate(zip(steps, data["suites"][key], strict=True)):
            require(step.name == row["name"] and row["inputs"] == fingerprint([step.request, step.files]),
                    ("different inputs", key, step.name))
            pair = []
            for mode, stream in zip(("hot", "cold"), streams, strict=True):
                code = row[mode]
                used.add(code)
                frame = replies[code].encode()
                stream.update(frame)
                pair.append(decode(frame))
                if key == "late":
                    require(code == late_rows[i][mode], "different prior reply")
            if isinstance(step, (Case, Layer)):
                step.check(*pair)
            else:
                check_pair(step, *pair)
        if key == "edges":
            require([s.hexdigest() for s in streams] == [legacy["hot"], legacy["fresh"]],
                    "different prior sequence")
    require(used == replies.keys(), "extra frames")


def collect(binaries):
    previous = decode(RESULTS.read_bytes())
    data = dict(programs={k: digest(v) for k, v in binaries.items()}, replies={}, suites={})
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for key, steps in sequences().items():
            folder = work / key
            folder.mkdir()
            rows = data["suites"][key] = []
            prior = set()
            with ExitStack() as stack:
                sessions = [stack.enter_context(launch(path, folder)) for path in binaries.values()]
                for step in steps:
                    request, files = wire(step.request), step.files
                    for stale in prior - files.keys():
                        (folder / stale).unlink()
                    write(folder, files)
                    prior = files.keys()
                    hot = [exchange(p, request) for p in sessions]
                    cold = []
                    for path in binaries.values():
                        with TemporaryDirectory(dir=work) as fresh:
                            write(Path(fresh), files)
                            with launch(path, fresh) as proc:
                                raw = exchange(proc, request)
                                finish(proc, not decode(raw)["ok"])
                                cold.append(raw)
                    require(hot[0] == hot[1] and cold[0] == cold[1], ("different response", key, step.name))
                    for raw in (hot[0], cold[0]):
                        data["replies"][sha(raw)] = raw.decode()
                    rows.append(dict(name=step.name, inputs=fingerprint([step.request, files]),
                                     hot=sha(hot[0]), cold=sha(cold[0])))
                for proc in sessions:
                    finish(proc, True)
        for name, path in binaries.items():
            locks = exercise(path, work / "locks" / name, work / "cache" / name,
                             previous["outputs"], {k: v["issue"] for k, v in previous["errors"].items()})
            require(locks == previous["locks"], "compiler-dependent lock")
        data["locks"] = locks
    require(data["programs"] == {k: digest(v) for k, v in binaries.items()}, "changed compiler")
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--rc2", type=Path)
    cli.add_argument("--candidate", type=Path)
    cli.add_argument("--output", type=Path)
    args = cli.parse_args()
    if args.rc2 and args.candidate:
        signal.signal(signal.SIGALRM, timeout)
        data = collect(dict(rc2=args.rc2.resolve(), candidate=args.candidate.resolve()))
    elif not any(vars(args).values()):
        data = decode(gzip.decompress(OUTPUT.read_bytes()))
    else:
        cli.error("provide both programs, or no arguments for offline verification")
    validate(data)
    if args.output:
        with args.output.open("xb") as stream:
            stream.write(gzip.compress(encoded(data), mtime=0))
    elif args.rc2:
        require(encoded(data) == gzip.decompress(OUTPUT.read_bytes()), "archive differs")
    print(sum(map(len, data["suites"].values())), "steps x 2 modes x 2 programs and lock checks")
