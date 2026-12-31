"""V1 replay cost on public Pipeline and Alu32, with independent Python expectations."""
from hashlib import sha256
from pathlib import Path

from ..example_history import ROOT
from ..stage72 import require
from ..stage74 import encoded

HERE = Path(__file__).resolve().parent
STATIC = "d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168"
LLVM = "7524e2f6fa36f87538aa34ccce0aa5fa418dfff8ecd93f3c1d802d05d2bf9e7b"
SOURCES = {
    "Pipeline": ("examples/pipeline/next.xdl",
                 "995fc87b8b73f21b41117b094524143a0055343589341461959e59a88e5a38e9"),
    "Alu32": ("examples/rv32/Alu32.xdl",
              "b8de98f9c24c54fce6edb4afaf4efe389e2a195c889b0898b7d4b17e70ae279d"),
}
CASES = ("pipe", "alu", "event", "held")
LENGTHS = (2, 256, 4096, 16384)
JIT = ("lower", "parse", "optimize", "compile")


def sha(data):
    return sha256(data).hexdigest()


def alu(n):
    mask = 2**32 - 1
    for i in range(n):
        a = (i * 1664525 + 1013904223) & mask
        b = (i * 2654435761 + 37) & mask
        x, y = ((v ^ 2**31) - 2**31 for v in (a, b))
        shift = b & 31
        outputs = (a + b, a << shift, int(x < y), int(a < b), a ^ b,
                   a >> shift, a | b, a & b, a - b, x >> shift)
        op = i % len(outputs)
        yield dict(inputs=dict(a=a, b=b, op=13 if op == 9 else op),
                   expect=dict(y=outputs[op] & mask))


def pipe(n, events, held):
    # The second stage always takes the first stage's OLD value on a rising edge.
    old = dict(valid_out=None, data_out=None)
    first = None
    prev = 0
    for i in range(n):
        clk = (0, 1, 1, 0, 1, 0, 0, 1)[i % 8]
        j = i // 8 if held else i
        reset = int(i % 257 in (0, 1, 2))
        d = (j * 73 + 17) % 256
        valid = int(j % 5 != 3)
        inputs = dict(rst=reset, valid_in=valid, data_in=d)
        row = dict(inputs=inputs)
        if events:
            inputs["clk"] = clk
        elif i:
            row["before"] = old
        if not events or (not prev and clk):
            if reset:
                first = old = dict(valid_out=0, data_out=0)
            else:
                old, first = first, dict(valid_out=valid, data_out=d if valid else 0)
        prev = clk
        require(old is not None, "missing synchronous reset")
        yield dict(row, expect=old)


def reply(top, hit, trace):
    fields = encoded(dict(version=1, artifacts={}, ok=True, top=top, plan_reused=hit,
                          rebuilt=[], reused=[top], timing_rebound=False))
    return fields[:-2] + b',"trace":[' + trace + b']}\n'


class Fixture:
    def __init__(self, name, root=None):
        self.name = name
        self.events = name in ("event", "held")
        self.kind = "event" if self.events else "sample"
        self.top = "Alu32" if name == "alu" else "Pipeline"
        path, signature = SOURCES[self.top]
        source = (ROOT / path).read_bytes()
        require(sha(source) == signature, "changed public circuit")
        self.source = self.top + ".xdl"
        if root:
            (root / self.source).write_bytes(source)
        n = LENGTHS[-1]
        rows = alu(n) if name == "alu" else pipe(n, self.events, name == "held")
        self.lines, self.views, self.gold = [], [], {}
        last, same, rising, stopped, unknown = None, 0, 0, 0, 0
        for i, row in enumerate(rows, 1):
            self.lines.append(encoded(row))
            data = row["inputs"].copy()
            clk = data.pop("clk", None)
            if self.events:
                rising += int(i > 1 and clk > previous)
                stopped += int(i > 1 and clk == previous)
                previous = clk
            same += int(data == last)
            last = data
            unknown += int(None in row["expect"].values())
            view = {self.kind: i, "after": row["expect"]}
            if not self.events:
                view["before"] = row.get("before")
            self.views.append(encoded(view).rstrip())
        self.info = dict(source=signature, same=same, rising=rising, stopped=stopped,
                         unknown=unknown, files={})
        for size in LENGTHS:
            data = b"".join(self.lines[:size])
            if root:
                (root / self.file(size)).write_bytes(data)
            traces = {}
            for engine in (("interpreter",) if self.events else ("interpreter", "orc")):
                end = dict(status="ok", engine=engine, checked=size, **{self.kind+"s": size})
                trace = b",".join([*self.views[:size], encoded(end).rstrip()])
                self.gold[size, engine, True] = reply(self.top, True, trace)
                if size == 2:
                    self.gold[size, engine, False] = reply(self.top, False, trace)
                traces[engine] = sha(self.gold[size, engine, True])
            self.info["files"][str(size)] = dict(input=sha(data), bytes=len(data), traces=traces)

    def file(self, size):
        return f"{self.name}-{size}.jsonl"

    def request(self, filename=None, engine="interpreter", **extra):
        req = dict(version=1, top=self.source, **extra)
        if filename:
            req["events" if self.events else "sim"] = filename
            if engine == "orc":
                req["engine"] = engine
        return encoded(req)
