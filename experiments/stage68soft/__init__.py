"""Identify actual DFFEs by Q identity, then sample enables before and Q after each edge."""
from hashlib import sha256
import json
from pathlib import Path
import re

from xumi_tools.coverage import require
from ..stage64ram import DEPTH, INPUTS, OUTPUTS

HERE = Path(__file__).resolve().parent
NAMES = ("normal", "drop", "repeat", "reset")


def identify(module):
    """Every address selects a distinct physical enable shared by sixteen DFFEs."""
    ports = module["ports"]
    cells = {n: c["connections"] for n, c in module["cells"].items() if c["type"] == "SB_DFFE"}
    q = {pins["Q"][0]: name for name, pins in cells.items()}
    require(len(q) == len(cells) == DEPTH * 16, "duplicate or missing storage cell")
    sites, seen = [], set()
    for address in range(DEPTH):
        bus = module["netnames"][f"xumi$history${address}"]["bits"]
        require(len(bus) == len(set(bus)) == 16 and all(bit in q for bit in bus), "invalid Q bus")
        names = [q.pop(bit) for bit in bus]
        for bit, name in enumerate(names):
            pins = cells[name]
            require(pins["C"] == ports["rx_clk"]["bits"] and pins["D"] == [ports["sample"]["bits"][bit]]
                    and pins["Q"] == [bus[bit]], f"incorrect storage wiring {name}")
        enable, = cells[names[0]]["E"]
        require(isinstance(enable, int) and enable not in seen and
                all(cells[n]["E"] == [enable] for n in names), "aliased or partial enable")
        seen.add(enable)
        sites.append(names)
    require(not q, "unmatched storage Q")
    return sites


def instrument(text, names):
    """Add a bypass on only the last word's actual E and D inputs for the fault runs."""
    selected = {name: bit for bit, name in enumerate(names)}
    changed = set()

    def edit(match):
        name, bit, enable = match.groups()
        if name not in selected:
            return match[0]
        require(int(bit) == selected[name] and name not in changed, "incorrect target bit")
        changed.add(name)
        return (match[0].replace(f".D(sample[{bit}])", f".D(tb.poke ? tb.data[{bit}] : sample[{bit}])")
                .replace(f".E({enable})", f".E(tb.poke ? tb.allow : {enable})"))

    issue = re.sub(r"  SB_DFFE \\(\S+)  \(\n    \.C\(rx_clk\),\n"
                   r"    \.D\(sample\[(\d+)]\),\n    \.E\(([^)]+)\)", edit, text)
    require(len(changed) == 16, f"expected 16 targeted cells, got {len(changed)}")
    return issue


def bench(sites):
    declarations = [f"    wire [{n-1}:0] {key};" for key, n in (INPUTS | OUTPUTS).items()]
    ins = ", ".join(INPUTS)
    clock_bit = sum(list(INPUTS.values())[list(INPUTS).index("rx_clk")+1:])
    outputs = ", ".join(OUTPUTS)
    # Physically identical E across each row, D across rows except the injected fault.
    enables = ", ".join(f"dut.\\{row[0]} .E" for row in reversed(sites))
    last = ", ".join(f"dut.\\{name} .D" for name in reversed(sites[-1]))
    common = ", ".join(f"dut.\\{name} .D" for name in reversed(sites[0]))
    state = ", ".join(f"dut.\\xumi$history${i} " for i in reversed(range(DEPTH)))
    return "\n".join(["module tb;", *declarations, f"""    reg [{sum(INPUTS.values())-1}:0] drive, stimulus;
    reg [255:0] active;
    reg [15:0] data, sample255, shared;
    reg poke, allow, rising;
    integer step, fd, fault;
    assign {{{ins}}} = drive;
    BufferedMeter dut(.*);
    initial begin
        if (!$value$plusargs("fault=%d", fault)) $fatal;
        fd = $fopen("stimulus.txt", "r");
        step = 0;
        while ($fscanf(fd, "%b", stimulus) == 1) begin
            step = step + 1;
            // Stage the probes before changing either clock.
            active = {{{enables}}};
            sample255 = {{{last}}};
            shared = {{{common}}};
            rising = (rx_clk === 0) && stimulus[{clock_bit}];
            drive = stimulus;
            #1;
            if (!rx_clk) begin
                poke = (fault == 1 && step == 389) || (fault == 2 && step == 397)
                       || (fault == 3 && step == 337);
                allow = fault != 1;
                data = fault == 2 ? 16'd23163 : sample;
            end
            #1;
            $display("%0d %b %b", step, {{{ins}}}, {{{outputs}}});
            if (rising)
                $display("q %h %h %h %h", active, shared, sample255, {{{state}}});
        end
    end
endmodule
"""])


def commands(rows):
    """Construct the architectural acceptance stream without assuming a write delay."""
    require(not rows[0]["inputs"]["rx_clk"], "expected idle receive clock")
    for event, (prior, row) in enumerate(zip(rows, rows[1:]), 2):
        pins = row["inputs"]
        if not pins["rx_clk"] or prior["inputs"]["rx_clk"]:
            continue
        before = prior["expect"]
        if not pins["rx_rst"] and pins["take"] and before["pending"]:
            yield [event, before["cursor"], pins["sample"]]


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"))+"\n").encode()


def input_hash(rows):
    return sha256(b"".join(canonical(row["inputs"]) for row in rows)).hexdigest()
