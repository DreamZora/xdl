"""Paired library projects. The caller, binding and independent trace never change."""
from dataclasses import replace
from pathlib import Path

from experiments.legacy_release import source as v1_source
from ...stage13.cases import Case
from ...stage52.fixtures import copy_source
from ...stage46a.oracle import stream
from ...stage46a.projects import FILES as QUEUES
from ...stage46b import patterns
from ...stage46b.runner import MEMBERS

HERE = Path(__file__).resolve().parent
STD = Path("stdlib/std")
CODING = [STD / f"{n}.xum" for n in ("coding", *MEMBERS)]
REPLACED = {"XCount8.xum", "XPopCount.xum", "XDelay.xum"}


def cases():
    for w in (1, 8, 17, 64):
        words = range(1 << w) if w <= 8 else patterns(w)
        rows = [(dict(data_in=x), dict(count=x.bit_count())) for x in words]
        yield (Case("CountTop", dict(W=w), dict(data_in=w), dict(count=w.bit_length()), rows),
               dict(single=sum(out["count"] == 1 for _, out in rows),
                    highest=sum(out["count"] == w for _, out in rows),
                    zero=sum(out["count"] == 0 for _, out in rows)))
    for w, n in ((1, 1), (8, 2), (13, 3)):
        delay = stream("XDelay", dict(W=w, N=n))
        events = dict(held=0, cleared=0, bubbles=0, received=0)
        for x, _, pre in delay.vectors:
            if x["rst"]:
                events["cleared"] += pre["valid_out"]
            elif x["advance"]:
                events["received" if x["valid_in"] else "bubbles"] += 1
            else:
                events["held"] += pre["valid_out"]
        yield replace(delay, name="DelayTop", state_bits=n*(w+1)), events


def cmd(exe, work, case, native):
    key, paths = {"CountTop": ("coding", CODING), "DelayTop": ("queues", QUEUES)}[case.name]
    (work/STD).mkdir(parents=True, exist_ok=True)
    for path in paths:
        if native and path.name in REPLACED:
            (work/path).write_bytes((HERE/path.name).read_bytes())
        else:
            copy_source(v1_source(path.with_suffix(".xdl")), work/STD)
    top = case.name + ".xum"
    (work/top).write_bytes((HERE/top).read_bytes())
    args = [exe, top, "--library", f"std.{key}={STD}/{key}.xum"]
    for k, v in case.params.items():
        args.extend(["-P", f"{k}={v}"])
    return args


def faults(case, native):
    if case.key == "CountTop_W64":
        old, new = ("chunk[7].count", "chunk[6].count") if native else ("h.count", "g.count")
        return {"duplicate": (STD/"XPopCount.xum", old, new, (99, "after", "count", 1, 2))}
    if case.key == "CountTop_W8":
        old, new = ("pair[1]", "pair[0]") if native else ("a +& b", "a +& a")
        return {"pair": (STD/"XCount8.xum", old, new, (2, "after", "count", 1, 2))}
    if case.key == "DelayTop_W1_N1":
        return {"pause": (STD/"XDelay.xum", "advance ?", "1 ?", (3, "after", "data_out", 1, 0))}
    if case.key == "DelayTop_W13_N3":
        old = "data = data_in)" if native else "valid_in, data_in)"
        return {"payload": (STD/"XDelay.xum", old, old[:-1]+" ^ 1)", (5, "after", "data_out", 1, 0))}
    return {}
