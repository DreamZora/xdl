"""Repeated, reordered and malformed overlays with in-memory source changes."""
from pathlib import Path

ARCHIVE = Path(__file__).with_name("responses.json.gz")
PATHS = ("examples/hierarchy/Pair.xdl", "examples/hierarchy/Lane.xdl",
         "examples/counter/next.xdl", "examples/blink/next.xdl")
TOP = ("module Top[A:pos=2,B:pos=3](in x:bit,out y:bit){let v=b.q "
       "inst b=Wrap[P=B](x=a.q) inst a=Wrap[P=A](x=x) drive y=v}")
WRAP = "module Wrap[P:pos=1](in x:bit,out q:bit){let z=u.q inst u=Leaf[P=P](x=x) drive q=z}"
LEAF = "module Leaf[P:pos=1](in x:bit,out q:bit){drive q=x}"
UNUSED = "module Unused(in x:bit,out y:bit){drive y=x}"
ARGS = ({}, {"A": 2}, {"B": 3}, {"A": 2, "B": 3}, {"A": 9, "B": 3}, {"A": 9, "B": 9})


def request(t=TOP, w=WRAP, leaf=LEAF, unused=UNUSED, *, top=0, order=range(4), params=None):
    return dict(version=1, top=PATHS[top], libs=[PATHS[i] for i in order if i != top],
                overlays=dict(zip(PATHS, (t, w, leaf, unused), strict=True)),
                params=params or {}, emit=["signature", "sv", "v"])


def sequence(params):
    yield "base", request(params=params)
    yield "reorder", request(params=params, order=(2, 1, 3, 0))
    yield "parent_loop", request(t=TOP.replace("x=a.q", "x=b.q"), params=params)
    yield "child_loop", request(w=WRAP.replace("x=x", "x=u.q"), params=params)
    yield "unreachable", request(unused="module Unused( #", params=params)
    yield "duplicate", request(leaf="// changed\n" + LEAF, unused=UNUSED.replace("Unused", "Leaf"),
                               params=params)
    yield "rotate", request(TOP.replace("Top", "Leaf"), WRAP.replace("Wrap", "Top"),
                            LEAF.replace("Leaf", "Wrap"), params=params)
    yield "first_error", request(w=WRAP.replace("Wrap", "Other"), leaf="*", unused="import",
                                 params=params)
    for label in ("shift", "shift_again"):
        yield label, request("//\n" + TOP, "\n" + WRAP, "\n" + LEAF, "\n" + UNUSED, params=params)
    for name, root in (("leaf", 2), ("wrap", 1), ("back", 2)):
        for index, value in enumerate((2, 2, 3, 9)):
            yield f"{name}_{index}", request(top=root, params={"P": value})
    yield "return", request(params=params)
    yield "both_loop", request(t=TOP.replace("x=x", "x=b.q"), params=params)
    yield "restore", request(params=params)


def edits():
    for i, args in enumerate(ARGS):
        for label, req in sequence(args):
            yield f"{i}/{label}", req


def batch():
    broken = LEAF.replace("q=x", "q=missing")
    changed = LEAF.replace("q=x", "q=!x")
    collision = WRAP.replace("Wrap", "Top")
    yield "base", request()
    yield "reorder", request()
    yield "conflict", request(w=collision, leaf=broken)
    yield "conflict_reverse", request(w=collision, leaf=broken, order=(3, 2, 1, 0))
    yield "restore", request()
    yield "bad_body", request(leaf=broken)
    yield "negate", request(leaf=changed)
    yield "renamed", request(w=WRAP.replace("Wrap", "Other"))
    yield "negate_again", request(leaf=changed)
    yield "original", request()


SUITES = {"edits": edits, "batch": batch}
