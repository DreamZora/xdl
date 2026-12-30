"""Reference based on endpoint snapshots and per-lane accepted sample histories."""

from pathlib import Path
from random import Random

HERE = Path(__file__).resolve().parent
TASKS = {
    "hub": (("frame", "unframe", "bypass"), (1, 5, 9)),
    "press": (("press_lane", "sample_delay"), (1, 4, 9)),
}


def pins(task, width):
    if task == "hub":
        return (dict(rst=1, take_a=1, take_b=1, data_a=width, data_b=width,
                     mark_a=1, mark_b=1, tail_a=1, tail_b=1),
                dict(wire_a=width+2, wire_b=width+2, left=width, right=width,
                     marks=2, tails=2, live=width))
    return (dict(rst=1, clear=1, el=1, er=1, ed=1, dl=width, dr=width, dd=width+1),
            dict(yl=width, yr=width, yd=width+1))


def hub(width, upgraded, public):
    rng = Random(15601 + width)
    saved = [(0, 0, 0)] * 2

    def wire(mark, data, tail):
        return mark * (2 << width) + data * 2 + tail if upgraded else data * 4 + tail * 2 + mark

    def outputs(a, b):
        (ma, da, ta), (mb, db, tb) = saved
        return dict(wire_a=wire(ma, da, ta), wire_b=wire(mb, db, tb), left=da, right=db,
                    marks=ma+2*mb, tails=ta+2*tb, live=a ^ b)

    for i in range(6 if public else 257):
        a, b = rng.getrandbits(width), rng.getrandbits(width)
        if public:
            a = b = i + 1
        elif i == 1:
            a, b = 1, 0
        p = dict(rst=int(i % 37 == 0), take_a=i % 2, take_b=(i+1)//2 % 2,
                 data_a=a, data_b=b, mark_a=i//4 % 2, mark_b=i//8 % 2,
                 tail_a=i//16 % 2, tail_b=i//32 % 2)
        row = dict(inputs=p)
        if i:
            row["before"] = outputs(a, b)
        for k, slot in enumerate(("a", "b")):
            if p["rst"]:
                saved[k] = (0, 0, 0)
            elif p["take_" + slot]:
                saved[k] = tuple(p[field + "_" + slot] for field in ("mark", "data", "tail"))
        yield dict(row, expect=outputs(a, b))


def press(width, upgraded, public):
    rng = Random(15602 + width)
    streams = {k: [0, 0] for k in "lrd"}

    def outputs():
        return {"y" + k: history[-2 if upgraded and k == "r" else -1]
                for k, history in streams.items()}

    for i in range(6 if public else 257):
        dl, dr, dd = [rng.getrandbits(w) for w in (width, width, width+1)]
        if public:
            dl, dr, dd = i, i+1, 2*i
        elif i == 1:
            dl, dr, dd = 0, 1, 3
        p = dict(rst=int(i % 43 == 0), clear=i//8 % 2, el=(i+1)//2 % 2,
                 er=i % 2, ed=(i+3)//4 % 2, dl=dl, dr=dr, dd=dd)
        row = dict(inputs=p)
        if i:
            row["before"] = outputs()
        for k in streams:
            if p["rst"] or (k == "r" and p["clear"]):
                streams[k] = [0, 0]
            elif p["e" + k]:
                streams[k].append(p["d" + k])
        yield dict(row, expect=outputs())


def rows(task, width, upgraded=True, public=False):
    return list((hub if task == "hub" else press)(width, upgraded, public))


def sources(task):
    return [name + ".xdl" for name in (task, *TASKS[task][0])]


def request(task, width):
    top, *libs = sources(task)
    return dict(top=top, libs=libs, params={"W": width}, version=1)
