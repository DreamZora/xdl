"""Evaluate the recovered graph. No design or physical plan is an input."""
from collections import Counter

from frames import check

WIDTH = 23
N = 1 << WIDTH
MASK = (1 << N)-1


def plane(bit):
    if bit < 3:
        chunk = bytes([(0xaa, 0xcc, 0xf0)[bit]])
    else:
        run = 1 << (bit-3)
        chunk = bytes(run) + b"\xff"*run
    return int.from_bytes(chunk * (N//8//len(chunk)), "little")


INPUTS = [plane(i) for i in range(WIDTH)]


def lut(value, args):
    half = (1 << len(args)) // 2
    if not args:
        return MASK if value else 0
    a, b = value & ((1 << half)-1), value >> half
    low = lut(a, args[:-1])
    return low if a == b else low ^ (args[-1] & (low ^ lut(b, args[:-1])))


def compute(graph, state):
    """Return simultaneous D samples and controls for one or many inputs."""
    levels = {(q, graph.used[q].mode["output"]): v for q, v in state.items()}
    pending = {name for name, c in graph.used.items() if c.role in ("fixed", "logic", "adder")}

    def read(name, pin):
        return levels[graph.drivers[name, pin]]

    while pending:
        before = len(pending)
        for name in list(pending):
            cell = graph.used[name]
            m = cell.mode
            if not all(graph.drivers[name, p] in levels for p in cell.inputs):
                continue
            if cell.role == "adder":
                carry = read(name, m["carry_in"])
                for p, out in zip(m["a"], m["sum"], strict=True):
                    a = read(name, p)
                    levels[name, out] = a ^ carry
                    carry &= a
                if "carry_out" in m:
                    levels[name, m["carry_out"]] = carry
            else:
                levels[name, m["output"]] = lut(cell.truth, [read(name, p) for p in m["inputs"]])
            pending.remove(name)
        check(len(pending) < before, "unresolved combinational input")
    samples = {}
    for name in graph.names("register"):
        if name not in state:
            continue
        mode = graph.used[name].mode
        data = read(name, mode["input"])
        if "enable" in mode:
            gate = read(name, mode["enable"]["pin"])
            data = state[name] ^ (gate & (state[name] ^ data))
        samples[name] = data
    return samples, read


def inventory(graph):
    """Identify the low bit and the other operands by walking carry inputs."""
    segments = graph.names("adder")
    entry = {}
    for name in segments:
        pin = graph.used[name].mode["carry_in"]
        parent, port = graph.drivers[name, pin]
        check(parent not in entry, "carry fanout")
        entry[parent] = name
        if parent in segments:
            check(graph.used[parent].mode.get("carry_out") == port, "carry pin")
    root, = set(entry)-set(segments)
    order = [root]
    chain = []
    ptr = root
    while ptr in entry:
        ptr = entry[ptr]
        chain.append(ptr)
        order.extend(graph.source(ptr, pin) for pin in graph.used[ptr].mode["a"])
    regs = set(graph.names("register"))
    check(set(order) < regs and len(order) == len(set(order)) == WIDTH and len(chain) == len(segments),
          "counter lanes")
    check("carry_out" not in graph.used[ptr].mode, "final carry")
    wire = graph.used[root].mode["input"]
    inv = graph.source(root, wire)
    check(graph.used[inv].role == "fixed" and graph.used[inv].truth == 1
          and len(graph.used[inv].inputs) == 1 and graph.source(inv, graph.used[inv].inputs[0]) == root,
          "low bit inverter")
    branches = dict(low=len(graph.paths[inv, graph.used[inv].inputs[0]]),
                    carry=len(graph.paths[chain[0], graph.used[chain[0]].mode["carry_in"]]))
    tap, = graph.names("logic")
    table = graph.used[tap]
    check(table.truth.bit_count() == 1, "comparison row count")
    result = dict(segments=[len(graph.used[x].mode["a"]) for x in chain],
                  dedicated=sum(not graph.paths[q, graph.used[q].mode["carry_in"]] for q in chain),
                  branches=branches, key=table.truth.bit_length()-1,
                  comparison_inputs=[order.index(graph.source(tap, p)) for p in table.inputs])
    return order, result


def controls(graph, order):
    regs = set(graph.names("register"))
    output, = graph.names("output")
    pad = graph.source(output, graph.used[output].mode["input"])
    clock, = graph.names("clock")
    button, = graph.names("input")
    clock_paths, reset_paths, reset, values = {}, {}, {}, {}
    for q in regs:
        m = graph.used[q].mode
        check(m["edge"] == "rising" and graph.source(q, m["clock"]) == clock, "clock input")
        clock_paths[q] = graph.paths[q, m["clock"]]
        r = m["async_reset"]
        reset[q] = graph.source(q, r["pin"])
        reset_paths[q] = graph.paths[q, r["pin"]]
        check(r["active_high"] == (reset[q] != button), "reset polarity")
        check(("enable" in m) == (q == pad), "unexpected enable")
        values[q] = int(r["value"])
    ext = {q for q in regs if reset[q] == button}
    local = regs-ext
    last, = {reset[q] for q in local}
    check(last in ext and len(ext) == 2, "release chain")
    first, = ext - {last}
    check(graph.source(last, graph.used[last].mode["input"]) == first, "release stage")
    lamp, = local-set(order)-{pad}
    check(values[first] == values[last] == 1 and values[pad] == values[lamp] == 0, "reset levels")
    pm = graph.used[pad].mode
    check(pm["enable"]["active_high"] and pm["priority"] == "reset", "pad priority")
    # Discover the first clock split from the whole fabric, not a rail name.
    spread = Counter(e["from"] for e in graph.edges.values())
    path = clock_paths[pad]
    split = next(i for i, e in enumerate(path) if spread[graph.edges[e]["from"]] > 1)
    prefixes = Counter()
    for q in regs-{pad}:
        prefix = 0
        for a, b in zip(path, clock_paths[q]):
            if a != b:
                break
            prefix += 1
        check(prefix >= split, "different clock root")
        prefixes[prefix] += 1
    clock_stats = dict(shared_prefix=prefixes, split_after=split,
                       same_as_pad=sum(n for k, n in prefixes.items() if k > split))
    initial = sum(values[q] << i for i, q in enumerate(order))
    reset_stats = dict(reset_paths=Counter(map(len, reset_paths.values())), pad_reset=len(reset_paths[pad]),
                       clock=clock_stats, initial=initial)
    # Stop high or low: both stages assert, then so do every local reset.
    # Deassertion without an edge must keep Q; simultaneous D samples use old Q.
    state = {q: 1 - values[q] for q in regs}

    def hold(button_high):
        for group in (ext, local):
            for q in group:
                active = not button_high if reset[q] == button else state[reset[q]]
                if active:
                    state[q] = values[q]

    hold(False)
    check(state == values, "stopped assertion")
    hold(True)
    check(state == values, "stopped release")
    steps = []
    for n in range(3):
        old = state.copy()
        d, _ = compute(graph, old)
        for q in regs:
            active = reset[q] != button and old[reset[q]]
            state[q] = values[q] if active else d[q] & 1
        hold(True)
        count = sum(state[q] << i for i, q in enumerate(order))
        steps.append([state[first], state[last], count, state[lamp], state[pad]])
    check(steps[:2] == [[0, 1, initial, 0, 0], [0, 0, initial, 0, 0]], "release edges")
    reset_stats["rising"] = steps
    return lamp, pad, reset_stats


def evaluate(graph):
    count, result = inventory(graph)
    lamp, pad, resets = controls(graph, count)
    control = graph.used[pad].mode["enable"]["pin"]
    state = dict(zip(count, INPUTS, strict=True))
    terminal = None
    for lit in (0, 1):
        state[lamp] = state[pad] = MASK if lit else 0
        d, read = compute(graph, state)
        tick = read(pad, control)
        if tick.bit_count() != 1:
            first = (tick & -tick).bit_length()-1
            check(False, f"nonunique tick: {tick.bit_count()} hits, first index {first}")
        if terminal is None:
            terminal = tick.bit_length()-1
        check(tick == 1 << terminal, "lamp-dependent tick")
        for i, q in enumerate(count):
            mismatch = d[q] ^ ((INPUTS[i] >> 1) & ~tick)
            check(not mismatch, f"count[{i}] at {(mismatch & -mismatch).bit_length()-1}")
        for label, q in (("lamp", lamp), ("pad", pad)):
            mismatch = d[q] ^ state[lamp] ^ tick
            check(not mismatch, f"{label} at {(mismatch & -mismatch).bit_length()-1}")
    hit = resets["initial"] == terminal
    first = 0 if hit else (resets["initial"]+1) % N
    check(resets["rising"][2] == [0, 0, first, int(hit), int(hit)], "first business edge")
    return graph.report() | resets | result | dict(terminal=terminal, states=2*N, mismatches=0)


if __name__ == "__main__":
    import json
    from decode import Graph, load, payload

    device, raw = load()
    print(json.dumps(evaluate(Graph(device, payload(raw))), indent=2))
