"""Independent routed setup check. Only accepts nextpnr's integer-ps SDF dialect."""
from decimal import Decimal
from hashlib import sha256
from math import ceil
from pathlib import Path
import re
import tomllib

from xumi_tools.coverage import require
from . import routed

POLICY = tomllib.loads((Path(__file__).resolve().parents[1]/"policy.toml").read_text())
DATABASE = POLICY["timing_sha256"]


def delays(library, block, sources):
    require(sha256(library).hexdigest() == DATABASE, "unverified UP5K timing database")
    _, sep, table = library.decode().partition("CELL " + block + "\n")
    require(sep, "missing DSP timing mode")
    arcs = {}
    for line in table.split("\nCELL ", 1)[0].splitlines():
        match = re.fullmatch(r"IOPATH\s+([AB])\[(\d+)\]\s+O\[(\d+)\]\s+(\S+)\s+(\S+)", line)
        if not match:
            continue
        op, i, o, rise, fall = match.groups()
        key = (f"{op}_{i}", int(o))
        if key[0] in sources and int(o) < 16:
            require(key not in arcs, "duplicate bypass arc")
            arcs[key] = max(Decimal(t.split(":")[2]) for t in (rise, fall))
    # Also keep the library's B[odd] -> O[odd-1] physical arcs.
    expected = {(pin, out) for pin in sources for out in range(16)
                if int(pin[2:]) <= out or (pin[0] == "B" and out % 2 == 0 and int(pin[2:]) == out+1)}
    require(set(arcs) == expected and all(d > 0 for d in arcs.values()), "incomplete bypass library")
    return arcs


def worst(*triples):
    delays = []
    for triple in triples:
        low, mid, high = map(int, triple.split(":"))
        require(0 <= low <= mid <= high, "unordered SDF delays")
        delays.append(high)
    return max(delays)


class Sdf:
    def __init__(self, body):
        require(re.findall(r"\(TIMESCALE ([^)]+)\)", body) == ["1ps"], "unexpected SDF timescale")
        self.wires = {}
        self.cells = {}
        # This adapter supports only simple pin names emitted by nextpnr.
        for line in body.splitlines():
            if "(INTERCONNECT " not in line:
                continue
            row = re.fullmatch(r"\s*\(INTERCONNECT (\S+) (\S+) \(([0-9:]+)\) \(([0-9:]+)\)\)", line)
            require(row, "unsupported SDF interconnect")
            src, dst, rise, fall = row.groups()
            key = (src.replace("\\", ""), dst.replace("\\", ""))
            require(key not in self.wires, "duplicate SDF net")
            self.wires[key] = worst(rise, fall)
        for part in body.split("(CELL\n")[1:]:
            if '(CELLTYPE "ICESTORM_LC")' not in part:
                continue
            name, = re.findall(r"\(INSTANCE (\S+)\)", part)
            name = name.replace("\\", "")
            require(name not in self.cells, "duplicate SDF cell")
            self.cells[name] = part

    def wire(self, a, b):
        require((a, b) in self.wires, f"missing SDF interconnect {a} -> {b}")
        return self.wires[a, b]

    def clk_q(self, cell):
        rows = re.findall(r"\(IOPATH CLK O \(([0-9:]+)\) \(([0-9:]+)\)\)", self.cells[cell])
        require(len(rows) == 1, f"missing or duplicate CLK to O at {cell}")
        return worst(*rows[0])

    def setup(self, cell):
        rows = re.findall(r"\(SETUPHOLD \((\w+) I0\) \(posedge CLK\) \(([0-9:]+)\)", self.cells[cell])
        require(sorted(edge for edge, _ in rows) == ["negedge", "posedge"], f"missing setup at {cell}")
        return worst(*(t for _, t in rows))


def check(module, sdf, library, contract, policy, expected_mode):
    mac, clock, sources, sinks = routed(module, contract, policy, expected_mode)
    signed, width = expected_mode
    block = f"SB_MAC16_MUL_{'S' if signed else 'U'}_{width}X{width}_BYPASS"
    arcs = delays(library, block, sources)
    s = Sdf(sdf)
    # nextpnr's global clock delay must be common to launch and capture.
    clocks = {s.wire(clock + "/GLOBAL_BUFFER_OUTPUT", c + "/CLK")
              for c in set(sources.values()) | set(sinks)}
    require(len(clocks) == 1, "nonuniform clock insertion outside supported scope")
    paths = []
    for (pin, out), delay in sorted(arcs.items()):
        launch, capture = sources[pin], sinks[out]
        clock_q = s.clk_q(launch)
        first = s.wire(launch + "/O", mac + "/" + pin)
        second = s.wire(f"{mac}/O_{out}", capture + "/I0")
        setup = s.setup(capture)
        fixed = clock_q + first + second + setup
        paths.append(dict(pin=pin, output=out, launch=launch, capture=capture,
                          clock_q=clock_q, into_dsp=first, logic=str(delay),
                          from_dsp=second, setup=setup, total_ps=fixed+ceil(delay),
                          truncated_ps=fixed+int(delay)))
    per_output = [max(p["total_ps"] for p in paths if p["output"] == i) for i in range(16)]
    critical = max(paths, key=lambda p: p["total_ps"])
    delay = critical["total_ps"]
    slack = contract["period_ps"] - delay
    return dict(cell=mac, block=block, source_registers=len(set(sources.values())),
                output_registers=len(sinks), pin_pairs=len(paths), common_clock_ps=clocks.pop(),
                per_output_ps=per_output, critical=critical, slack_ps=slack,
                status="met" if slack >= 0 else "violated"), paths
