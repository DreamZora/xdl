"""A legal feedback path through two specializations of the same explicit library."""
from hashlib import sha256
import json

from xumi_tools.project import encoded

CELL = "cells/Gate.xdl"
GATE = """module Gate[K: pos = 1](in c: clock, in r: reset, in d: bit, out q: bit) {
    sync rising(c) reset high(r) {
        reg saved: bit = 0
        if K == 1 { let selected = d }
        else { let selected = saved }
        next saved = d
        drive q = selected
    }
}
"""
LAYER = """import local.cells as C
module Layer[K: pos = 1](in c: clock, in r: reset, in d: bit, out q: bit) {
    sync rising(c) reset high(r) {
        inst inner = C.Gate[K = K](c = c, r = r, d = d)
        drive q = inner.q
    }
}
"""
TOP = """module Top(in clk: clock, in rst: reset, in x: bit, in addr: uint[1],
           out feed: bit, out held: bit, out word: uint[8]) {
    sync rising(clk) reset high(rst) {
        inst first = Layer[K = 1](c = clk, r = rst, d = x ^ last.q)
        inst last = Layer[K = 2](c = clk, r = rst, d = first.q)
        inst lut = Table(c = clk, r = rst, addr = addr)
        drive feed = first.q
        drive held = last.q
        drive word = lut.q
    }
}
"""
TABLE = """module Table(in c: clock, in r: reset, in addr: uint[1], out q: uint[8]) {
    sync rising(c) reset high(r) {
        rom words: uint[8] depth 2 init CODE
        port data = read_now(words, addr)
        drive q = data
    }
}
"""
MANIFEST = """version = 1
top = "Top"
source = "Top.xdl"
libs = ["Layer.xdl", "Table.xdl"]
timing = ["board.xdlt"]
[libraries]
"local.cells" = "cells/index.xdl"
[images]
CODE = "code.hex"
[tests]
smoke = "steps.jsonl"
"""
FILES = {
    "Top.xdl": TOP, "Layer.xdl": LAYER, "Table.xdl": TABLE, CELL: GATE,
    "cells/index.xdl": 'library Cells { export Gate from "Gate.xdl" }\n',
    "code.hex": "14\n85\n", "xdl.toml": MANIFEST,
    "board.xdlt": "timing for Top { clock clk = 10ns }\n",
}
REQUEST = dict(version=1, top="Top.xdl", libs=["Layer.xdl", "Table.xdl"],
               libraries={"local.cells": "cells/index.xdl"}, images={"CODE": "code.hex"},
               timing=["board.xdlt"], sim="steps.jsonl",
               emit=["ir", "signature", "sv", "v", "map", "source-graph", "timing"])
INPUTS = [dict(rst=r, x=x, addr=a) for r, x, a in [
    (1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0), (1, 0, 1), (0, 1, 1),
]]


def fingerprint(value):
    return sha256(encoded(value)).hexdigest()


def model(mode="base"):
    """The current inputs apply to both samples. Only held changes at the edge."""
    def pins():
        feed = x if mode == "straight" else x ^ held
        word = (0x14, 0x75 if mode == "image" else 0x85)[inputs["addr"]]
        extra = {"echo": feed} if mode == "port" else {}
        return dict(feed=feed, held=held, word=word, **extra)

    held = None
    rows = []
    for index, inputs in enumerate(INPUTS, 1):
        x, reset = inputs["x"], inputs["rst"]
        before = None if held is None else pins()
        held = 0 if reset else before["feed"] ^ int(mode == "leaf")
        rows.append(dict(sample=index, before=before, after=pins()))
    return rows


def snapshot(changes, mode="base"):
    rows = []
    for inputs, row in zip(INPUTS, model(mode), strict=True):
        entry = dict(inputs=inputs)
        if mode != "raw":
            entry["expect"] = row["after"]
            if row["before"] is not None:
                entry["before"] = row["before"]
        rows.append(json.dumps(entry) + "\n")
    return FILES | changes | {"steps.jsonl": "".join(rows)}


def write(root, files):
    for path, contents in files.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(contents, encoding="utf-8")
