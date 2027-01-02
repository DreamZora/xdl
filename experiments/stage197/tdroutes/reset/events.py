"""Two-state event checks on placed divider cells, independent of the Xumi simulator."""
from copy import deepcopy
import re

from frames import check

STAGES = ("xumi$sys$release[0]", "xumi$sys$release[1]")
COUNTER = tuple(f"count[{i}]" for i in range(23))
USERS = (*COUNTER, "lit", "pad")
STATES = (*STAGES, *USERS)


def reset_trace(init, stop):
    # (clk, key_n, first release Q, second Q, counter, internal LED, pad Q)
    reset = (1, 1, init, 0, 0)
    half = (0, 1, init, 0, 0)
    released = (0, 0, init, 0, 0)
    running = (0, 0, init + 1, 0, 0)
    return [
        (stop, 0, *reset), (stop, 1, *reset), (stop, 1, *reset), (0, 1, *reset),
        (1, 1, *half), (0, 1, *half), (1, 1, *released), (0, 1, *released),
        (1, 1, *running), (1, 1, *running), (0, 1, *running), (1, 1, 0, 0, init + 2, 0, 0),
        (1, 0, *reset), (0, 0, *reset), (1, 0, *reset), (0, 0, *reset),
        (0, 1, *reset), (1, 1, *half), (1, 0, *reset), (1, 1, *reset),
        (0, 1, *reset), (1, 1, *half), (0, 1, *half), (1, 1, *released),
        (0, 1, *released), (1, 1, *running),
    ]


def lamp_trace(end, lamp):
    before = (0, 0, end, lamp, lamp)
    after = (0, 0, 0, 1-lamp, 1-lamp)
    return [(1, 1, *before), (0, 1, *before), (1, 1, *after), (1, 1, *after),
            (0, 1, *after), (1, 1, 0, 0, 1, 1-lamp, 1-lamp)]


def signals(cells, state, clock, key_n):
    nets = {cells["clk"]["outputs"]["O"]: clock, cells["key_n"]["outputs"]["O"]: key_n}
    for name, value in state.items():
        nets[cells[name]["outputs"]["Q"]] = value
    # Evaluate the actual data path, including both carry outputs and the
    # active key row. Never assume a D pattern to make a reset observable.
    gates = [c for c in cells.values() if c["kind"].startswith(("adder:", "truth:")) or c["kind"] == "lut"]
    check(len(gates) == 26, "combinational inventory")
    while gates:
        previous = len(gates)
        for gate in gates.copy():
            ins, outs, kind = gate["inputs"], gate["outputs"], gate["kind"]
            if not all(net in nets for net in ins.values()):
                continue
            if kind.startswith("adder:"):
                _, width, operand, entry, exit_kind = kind.split(":")
                check(operand == "a" and entry in ("1", "in"), "increment segment")
                carry = 1 if entry == "1" else nets[ins["CI"]]
                for bit in range(int(width)):
                    x = nets[ins[f"A{bit}"]]
                    nets[outs[f"Q{bit}"]] = carry ^ x
                    carry &= x
                if exit_kind == "out":
                    nets[outs["QCO"]] = carry
            else:
                index = sum(nets[ins[f"I{i}"]] << i for i in range(len(ins)))
                table = gate["params"] if kind == "lut" else kind.removeprefix("truth:")
                nets[outs["O"]] = int(table[index])
            gates.remove(gate)
        check(len(gates) < previous, "undriven feedback")
    return nets


def replay(cells, prior, count, lamp, trace, omitted=None):
    # Begin with both release flops inactive. The first observation is a
    # level change, not an implicit clock edge.
    state = {name: count >> i & 1 for i, name in enumerate(COUNTER)}
    state.update(dict.fromkeys(STAGES, 0))
    state.update(lit=lamp, pad=lamp)
    for event, (clk, key_n, first, second, expected, lit, led) in enumerate(trace, 1):
        nets = signals(cells, state, clk, key_n)
        rising = prior == 0 and clk == 1
        updated = state.copy()
        for name in STATES:
            cell = cells[name]
            pins = cell["inputs"]
            _, polarity, value, *_ = cell["kind"].split("_")
            if name != omitted and nets[pins["ARST"]] == int(polarity == "high"):
                updated[name] = int(value)
                if name in STAGES:
                    # Asynchronous assertion reaches the user flops without
                    # waiting for a clock. Clocked release does not.
                    nets[cell["outputs"]["Q"]] = int(value)
            elif rising and ("EN" not in pins or nets[pins["EN"]]):
                updated[name] = nets[pins["D"]]
        state = updated
        prior = clk
        observed = sum(state[n] << i for i, n in enumerate(COUNTER))
        if (state[STAGES[0]], state[STAGES[1]], observed, state["lit"], state["pad"]) != (
                first, second, expected, lit, led):
            return event
    return None


def audit(pairs, init, key):
    cells = {c["name"]: c for c, _ in pairs.values()}
    check(len(cells) == len(pairs), "duplicate cell")
    check({c["name"] for c in cells.values() if c["kind"].startswith("adff_")} == set(STATES),
          "release and user inventory")
    clock = cells["clk"]["outputs"]["O"]
    reset = cells["key_n"]["outputs"]["O"]
    local = cells[STAGES[1]]["outputs"]["Q"]
    for name in STATES:
        cell = cells[name]
        pins = cell["inputs"]
        check(pins["CLK"] == clock and pins["ARST"] == (reset if name in STAGES else local),
              "clock or reset source")
        check(re.fullmatch("adff_(low|high)_[01]" + ("_ce_high" if name == "pad" else ""),
                           cell["kind"]) and ("EN" in pins) == (name == "pad"), "register type")
    for i, name in enumerate(COUNTER):
        check(cells[f"q[{i}]"]["inputs"]["I"] == cells[name]["outputs"]["Q"], "count tap")
    check(cells["led"]["inputs"]["I"] == cells["pad"]["outputs"]["Q"], "output tap")

    wrong_d = deepcopy(cells)
    a, b = (wrong_d[n]["inputs"] for n in STAGES)
    a["D"], b["D"] = b["D"], a["D"]
    early = deepcopy(cells)
    early[COUNTER[0]]["inputs"]["ARST"] = cells[STAGES[0]]["outputs"]["Q"]
    illegal_pad = deepcopy(cells)
    illegal_pad["pad"]["inputs"]["D"] = cells["lit"]["outputs"]["Q"]
    bypass = deepcopy(cells)
    del bypass["pad"]["inputs"]["EN"]

    other = init ^ ((1 << 23)-1)
    end = 5_996_927 + 1024 * key
    for level in (0, 1):
        reset_case = (level, other, 1, reset_trace(init, level))
        lamp_case = (0, end - 1, level, lamp_trace(end, level))
        check(replay(cells, *reset_case) is None, "reset event mismatch")
        check(replay(cells, *lamp_case) is None, "terminal event mismatch")
        for name in STATES:
            check(replay(cells, *reset_case, omitted=name) == 1, "missed asynchronous assertion: " + name)
        for mutant, probe, at in ((wrong_d, reset_case, 5), (early, reset_case, 7),
                                  (illegal_pad, lamp_case, 3), (bypass, lamp_case, 1)):
            check(replay(mutant, *probe) == at, f"wrong event signature {at}")
        check(replay(cells, *reset_case) is None and replay(cells, *lamp_case) is None, "event recovery")
    return dict(registers=len(STATES), reset_events=2*len(reset_trace(init, 0)),
                lamp_events=2*len(lamp_trace(end, 0)), stopped_levels=[0, 1],
                missing_assertions=2*len(STATES), first_event=dict(omitted=1, swapped_d=5, early=7,
                                                                  pad_polarity=3, pad_enable=1),
                restored=True)
