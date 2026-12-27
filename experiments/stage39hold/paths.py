"""Trace the actual data arcs in placed HX1K cells, without using register names."""
from functools import cache
import json

from ..stage33b.audit import require
from .oracle import crc


def support(cell):
    # Only connected pins that influence the truth table. These mappings
    # have no tied-together input signals or carry/secondary LUT outputs.
    pins = cell["connections"]
    inputs = {i: pins[f"I{i}"][0] for i in range(4) if pins[f"I{i}"]}
    require(not pins["LO"] and not pins["COUT"] and len(set(inputs.values())) == len(inputs),
            "review secondary outputs or tied pins")
    table = cell["parameters"]["LUT_INIT"][::-1]
    mask = sum(1 << i for i in inputs)
    return {f"I{i}": bit for i, bit in inputs.items() if
            any(table[k] != table[k ^ (1 << i)] for k in range(16) if not k & ~mask)}


def analyze(cells, timing):
    inputs = {cells[f"octet[{i}]$sb_io"]["connections"]["D_IN_0"][0]: i for i in range(8)}
    clk = cells["clk$sb_io"]["connections"]["D_IN_0"]
    clock, = [c["connections"]["GLOBAL_BUFFER_OUTPUT"] for c in cells.values()
              if c["connections"].get("USER_SIGNAL_TO_GLOBAL_BUFFER") == clk]
    logic, drivers, ff, ram = {}, {}, set(), set()
    for name, cell in cells.items():
        pins = cell["connections"]
        if cell["type"] == "ICESTORM_LC":
            q, = pins["O"]
            require(q not in logic, "multiple drivers")
            logic[q] = support(cell)
            drivers[q] = name
            if cell["parameters"]["DFF_ENABLE"] == "1":
                require(pins["CLK"] == clock and cell["parameters"]["NEG_CLK"] == "0", "FF clock")
                ff.add(q)
        elif cell["type"] == "ICESTORM_RAM":
            require(pins["RCLK"] == pins["WCLK"] == clock, "RAM clock")
            ram.update(bit for key, nets in pins.items() if key.startswith("RDATA_") for bit in nets)

    @cache
    def cone(q):
        if q in ff or q not in logic:
            return {q}
        return data(q)

    def data(q):
        return set().union(*(cone(bit) for bit in logic[q].values()))

    # Input byte -> storage-read or bypass register -> payload/CRC consumer.
    byte = {q: {inputs[b] for b in data(q) if b in inputs} for q in ff}
    arrivals = {}
    edge = "posedge " + next(iter(timing["fmax"]))
    for row in timing["detailed_net_timings"]:
        for ep in row["endpoints"]:
            if row["event"] == ep["event"] == edge:
                arrivals.setdefault((ep["cell"], ep["port"]), []).append((row["driver"], ep["delay"][1]))

    targets = set()
    payload_ff, payload_ram = {}, {}
    result = {}
    for bus, width in (("payload", 16), ("check", 8)):
        starts, sources, bits, endpoints, maximum = set(), set(), set(), [], []
        extra_ff = extra_ram = 0
        for index in range(width):
            q, = cells[f"{bus}[{index}]$sb_io"]["connections"]["D_OUT_0"]
            require(q in ff and q not in targets, "missing or duplicate registered output")
            targets.add(q)
            required = ({index} if bus == "payload" else
                        {i for i in range(16) if crc(1 << i) & (1 << index)})
            forward = {s for s in data(q) & ff if byte[s]}
            lanes = set().union(*(byte[s] for s in forward))
            require({i % 8 for i in required} <= lanes, f"lost forwarded lane at {bus}[{index}]")
            memory = data(q) & ram
            if bus == "payload":
                require(len(forward) == 1 and len(memory) == int(bool(ram)), "word bit sources")
                payload_ff[index], payload_ram[index] = forward, memory
            else:
                expected_ff = set().union(*(payload_ff[i] for i in required))
                expected_ram = set().union(*(payload_ram[i] for i in required))
                # XOR paths can reconverge and cancel. Count excess support
                # separately instead of equating reachability with influence.
                require(expected_ff <= forward and expected_ram <= memory, f"CRC sources at check[{index}]")
                extra_ff += len(forward - expected_ff)
                extra_ram += len(memory - expected_ram)
            starts.update(forward)
            sources.update(memory)
            bits.update(lanes)
            delays = []
            for port, bit in logic[q].items():
                if not cone(bit) & (forward | memory):
                    continue
                reports = arrivals.get((drivers[q], port), [])
                require(len(reports) == 1, f"missing/ambiguous timing at {drivers[q]}/{port}")
                driver, delay = reports[0]
                require(cells[driver]["connections"].get("O") == [bit] and delay > 0,
                        f"ambiguous or unmatched endpoint at {drivers[q]}/{port}")
                delays.append(delay)
            require(delays, f"no timed endpoint for {bus}[{index}]")
            endpoints.append(len(delays))
            maximum.append(round(max(delays), 3))
        require(len(bits) == 8 and sources == ram, "lost byte or RAM coverage")
        result[bus] = dict(launch_ff=len(starts), ram_bits=len(sources), data_pins=sum(endpoints),
                           max_delay_ns=maximum, extra_ff=extra_ff, extra_ram=extra_ram)
    return result


def paths(work):
    cells = json.loads((work/"routed.json").read_bytes())["modules"]["top"]["cells"]
    timing = json.loads((work/"timing.json").read_bytes())
    result = analyze(cells, timing)

    # The global fmax remains present when this one endpoint is missing.
    # Verify that a valid global report cannot hide partial coverage.
    low = cells["payload[0]$sb_io"]["connections"]["D_OUT_0"]
    consumer, = [k for k, v in cells.items() if v["connections"].get("O") == low]
    for row in timing["detailed_net_timings"]:
        row["endpoints"] = [ep for ep in row["endpoints"]
                            if ep["cell"] != consumer or not ep["port"].startswith("I")]
    try:
        analyze(cells, timing)
    except ValueError as error:
        require(str(error).startswith(f"missing/ambiguous timing at {consumer}/"),
                f"unexpected timing fault: {error}")
    else:
        raise ValueError("missing payload[0] timing was accepted")
    return result
