"""Deterministic levels including a full combinational memory scan with clocks held."""
from dataclasses import dataclass
from hashlib import sha256
import json

from .project import PINS


@dataclass(frozen=True)
class Case:
    name: str
    mode: str
    retained: int
    evict: bool = False
    external: bool = False


OFF = Case("uncached", "off", 4)
LOST = Case("dirty", "handoff", 0)
SAVED = Case("evicted", "handoff", 4, True)


class Stimulus:
    def __init__(self, case):
        cut = CUTS[case.retained] if case.external else None
        self.case, self.cut = case, cut
        self.events = []
        for n in range(800):
            for clk in (0, 1):
                reset = case.external and n == cut and clk
                self.events.append(dict(sys_clk=clk, io_clk=(2*n+clk+1)//2 % 2,
                    rst_n=int((n or clk) and not reset), gpio_i=int(case.evict and n >= 120),
                    scan=0, scan_addr=0))
        last = self.events[-1]
        self.events.extend(last | dict(scan=1, scan_addr=i) for i in range(256))

    def capture(self, design, compiler):
        text = "".join(json.dumps(dict(inputs=e))+"\n" for e in self.events)
        (design.work/"trace.jsonl").write_text(text)
        lines = design.xumi(compiler, "--events", "trace.jsonl", "--batch-size", "256").splitlines()
        count = len(self.events)
        if len(lines) != count+1 or json.loads(lines[-1]) != dict(
                status="ok", engine="interpreter", events=count, checked=0):
            raise ValueError("incomplete interpreter trace")
        rows = []
        for i, line in enumerate(lines[:-1]):
            record = json.loads(line)
            p = record["after"]
            if (record["event"] != i+1 or p.keys() != PINS.keys() or
                    any(type(p[k]) != int or not 0 <= p[k] < 1 << width for k, width in PINS.items())):
                raise ValueError(f"bad event {i}")
            rows.append(p)
        return rows


def pack(pins, rows):
    return ["".join(f"{p[k]:0{width}b}" for k, width in pins.items()) for p in rows]


def trace_digest(rows):
    return sha256(("\n".join(rows)+"\n").encode()).hexdigest()


# Fixed on the flat, non-interrupted eviction. Last cut cancels B after the fourth write.
CUTS = (199, 203, 207, 211, 212)
CASES = (OFF, LOST, SAVED, *(Case(f"cut-{n}", "handoff", n, True, True) for n in range(5)))
