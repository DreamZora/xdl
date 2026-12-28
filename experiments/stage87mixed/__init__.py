"""A pair of independent FIFO streams, plus the four exact 87b replays."""
import json
from pathlib import Path

from ..stage72 import require
from ..stage74 import encoded
from ..stage87decode import CASES as OLD, ROOT, Fixture, sha

HERE = Path(__file__).resolve().parent
CASES = (*OLD, "mixed")
LENGTHS = dict.fromkeys(OLD, 16384) | {"mixed": 4096}
SOURCES = {"Pairing.xdl": HERE / "Pairing.xdl", "Fifo2.xdl": ROOT / "examples/fifo2/next.xdl"}
LIMITS = (10**19-1, 10**19, 2**64-1, 2**64)


def rows(width, n):
    """Queue *pairs* of word and tag. Match against the oldest timestamp on acceptance."""
    data, times = [], []
    sent = stamped = count = 0
    waiting = marking = False

    def observe(take):
        pair = int(bool(data and times))
        pop = pair & take
        word, tag = data[0] if data else (0, 0)
        return dict(space=int(len(data) < 2 or pop), mark_space=int(len(times) < 2 or pop),
                    offer=pair, payload=word, id=tag, time_out=times[0] if times else 0,
                    delivered=count)

    mask = 2**width - 1
    words = (*LIMITS, mask, 0)
    for i in range(n):
        reset = int(i % 509 == 0)
        take = int(i % 11 not in (4, 5, 6) and i % 7 != 0)
        waiting |= i % 5 != 3
        marking |= i % 9 not in (2, 3)
        word = (words[sent] if sent < len(words)
                else (sent * 0x1a128b354fa9d72050060270a13751251) & mask)
        tag = (sent * 397 + 5) % 2048
        stamp = ((stamped+1) * 0xc12fa219d9025407) % 2**64
        row = dict(inputs=dict(push=int(waiting), mark=int(marking), take=take, rst=reset,
                               word=word, tag=tag, stamp=stamp))
        # Backpressure is combinational. Re-evaluate with this edge's take.
        if i:
            row["before"] = observe(take)
        if reset:
            data.clear()
            times.clear()
            waiting = marking = False
            count = 0
        else:
            if data and times and take:
                data.pop(0)
                times.pop(0)
                count = (count+1) % 256
            if waiting and len(data) < 2:
                data.append((word, tag))
                sent += 1
                waiting = False
            if marking and len(times) < 2:
                times.append(stamp)
                stamped += 1
                marking = False
        yield dict(row, expect=observe(take))


def fields(case, build=False, hit=False):
    defs = case.definitions if isinstance(case, Pairing) else [case.top]
    return encoded(dict(version=1, artifacts={}, ok=True, top=case.top, plan_reused=hit,
                        rebuilt=defs if build else [], reused=[] if build else defs,
                        timing_rebound=build))


class Pairing:
    name = "mixed"
    top = "Pairing"
    source = "Pairing.xdl"
    kind = "sample"
    events = False

    def __init__(self, width=129, root=None):
        self.width = width
        self.definitions = [f"Fifo2$W${width}", "Fifo2$W$11", "Fifo2$W$64", self.top]
        self.lines, self.views, self.gold = [], [], {}
        transferred = resets = stalled = replaced = wraps = 0
        seen = set()
        for i, row in enumerate(rows(width, LENGTHS[self.name]), 1):
            before, after = row.get("before"), row["expect"]
            inputs = row["inputs"]
            if inputs["rst"]:
                resets += 1
            elif before["offer"] and inputs["take"]:
                transferred += 1
                wraps += int(after["delivered"] == 0)
                seen.add(before["payload"])
                replaced += int(bool(inputs["push"] and inputs["mark"]))
            elif before["offer"]:
                stalled += 1
            self.lines.append(encoded(row))
            self.views.append(encoded(dict(sample=i, before=before, after=after)).rstrip())
        require(set((*LIMITS, 2**width-1)) <= seen, "boundary payload was never delivered")
        self.info = dict(transferred=transferred, resets=resets, stalled=stalled,
                         replaced=replaced, wraps=wraps, width=width)
        if root:
            for name, source in SOURCES.items():
                (root / name).write_bytes(source.read_bytes())
        for n in (2, LENGTHS[self.name]):
            if root:
                (root / self.file(n)).write_bytes(b"".join(self.lines[:n]))
            for engine in (("interpreter", "orc") if width == 128 else ("interpreter",)):
                end = encoded(dict(status="ok", engine=engine, checked=n, samples=n)).rstrip()
                trace = b",".join([*self.views[:n], end])
                for hit in (False, True):
                    header = fields(self, hit=hit)[:-2]
                    self.gold[n, engine, hit] = header + b',"trace":[' + trace + b']}\n'

    def file(self, n):
        return f"mixed-{n}.jsonl"

    def request(self, filename=None, engine="interpreter"):
        req = dict(version=1, top=self.source, libs=["Fifo2.xdl"], params=dict(W=self.width))
        if filename:
            req["sim"] = filename
            if engine == "orc":
                req["engine"] = engine
        return encoded(req)


def fixture(name, root=None):
    if name in OLD:
        return Fixture(name, root)
    return Pairing(128 if name == "narrow" else 129, root)


def mismatch(case, index):
    """Put two outputs and both phases at fault. Declaration order differs from JSON order."""
    row = json.loads(case.lines[index-1])
    phase = "before" if index == 1024 else "after"
    actual = row["before" if phase == "before" else "expect"]["payload"]
    bit = 1 << (case.width-1)
    for key in (("before", "expect") if phase == "before" else ("expect",)):
        row[key]["payload"] ^= bit
        row[key]["id"] ^= 1
    event = dict(kind="sample", index=index, phase=phase, signal="payload", actual=actual,
                 expected=actual ^ bit, inputs=row["inputs"])
    return encoded(row), event
