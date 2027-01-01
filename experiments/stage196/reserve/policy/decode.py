"""Recover Sedge from the seven real bytes and replay the customer scan, without a netlist."""
from itertools import product
import json
from pathlib import Path
import sys

BANKS = ("peat", "marl", "silt", "sand", "chalk")
LINES = ("creek", "reach", "cut", "weir", "chute")
PADS = dict(clk="13", ink="8", echo="5", solid="2")
STATES = tuple(product((0, 1), repeat=2))


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def events():
    # Reconstruct the 27 observations from the scan contract, not the simulation trace.
    dots = list(map(int, "110010111011"))
    previous = None
    after = dict(echo=None, solid=None)
    for n, dot in enumerate(dots, 1):
        yield dict(clk=0, ink=dot), after
        after = dict(echo=previous, solid=None if previous is None else int(previous + dot == 2))
        yield dict(clk=1, ink=dot), after
        if n in (1, 7):
            yield dict(clk=1, ink=0), after
        previous = dot
    yield dict(clk=0, ink=0), after


def branches(i, j):
    return {
        "clk": ["roll", "strike"], "ink": ["draw"],
        "cistern": ["pour", f"rib{i}"], "well": [f"vein{i}", "vent_out"],
        BANKS[i]: sorted([f"tip{i}", LINES[j]]),
    }


def decode(raw):
    check(len(raw) == 7, ("length", len(raw)))
    for bit, name in enumerate(("strike", "roll", "draw", "pour", "vent_out", "cistern", "well", "bay")):
        check(raw[6] & (1 << bit), f"disconnected {name}")
    active = [i for i, byte in enumerate(raw[:5]) if byte & 8]
    check(len(active) == 1, ("bank enables", active))
    i, = active
    check(all(index == i or not byte for index, byte in enumerate(raw[:5])), "idle bank writes")
    check(raw[i] & 0xd8 == 0xd8, "open bank")
    conduct = [j for j, bit in enumerate((3, 0, 4, 2, 1)) if raw[5] & (1 << bit)]
    check(len(conduct) == 1 and raw[5] < 32, f"bad bus selection {conduct}")
    j, = conduct
    truth = [(raw[i] >> bit) & 1 for bit in (2, 5, 0, 1)]

    def observe(newer, older):
        return dict(echo=older, solid=truth[older + 2*newer])

    # The enabled 'draw' and 'pour' switches form an unreset shift pair.
    # Observe every power-on trajectory before checking the transition relation.
    states = STATES
    level = None
    trace = []
    for index, (inputs, want) in enumerate(events(), 1):
        if level == 0 and inputs["clk"]:
            states = {(inputs["ink"], newer) for newer, _ in states}
        level = inputs["clk"]
        values = [observe(*s) for s in states]
        got = {key: values[0][key] if all(v[key] == values[0][key] for v in values) else None
               for key in want}
        check(got == want, f"event {index}: {want} != {got}")
        trace.append(got)
    transitions = []
    for (newer, older), pixel in product(STATES, (0, 1)):
        before = observe(newer, older)
        after = observe(pixel, newer)
        check(before == dict(echo=older, solid=newer & older)
              and after == dict(echo=newer, solid=pixel & newer), (newer, older, pixel))
        transitions.append(dict(state=[newer, older], pixel=pixel, hold=before, rising=after))
    return dict(pair=[i, j], pins=PADS, bank=BANKS[i], line=LINES[j], truth=truth,
                nets=branches(i, j), fins=2+3*i+1+3*j, trace=trace, transitions=transitions)


if __name__ == "__main__":
    print(json.dumps(decode(Path(sys.argv[1]).read_bytes())))
