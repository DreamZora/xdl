"""Decode F96 bytes against the sealed metal, never the submitted device or selected routes."""
from itertools import product


def active_rows(part, design):
    return [table for table in part.tables if table.ports[2] in design.truth]


def delays(part, design):
    # 40 ps to the table, then 90/130 ps through it. A chained signal
    # continues before the output pad; add the final 40 ps exactly once.
    paths = {}
    internal = {}
    for table in active_rows(part, design):
        u, v, out = table.ports
        dep = internal[out] = {}
        for pin, delay in ((u, 90), (v, 130)):
            for origin, prior in internal.get(pin, {pin: 0}).items():
                dep[origin] = prior + 40 + delay
                paths[origin, out] = dep[origin] + 40
    return paths


def readback(part, design, image):
    if len(image) != len(part.tables):
        return {"length": len(image)}, ["image.length"]
    bits = int.from_bytes(image, "little")
    active = active_rows(part, design)
    used = {bit for t in active for bit in t.gates if bit is not None}
    controls = {bit for t in part.tables for bit in t.gates if bit is not None}
    wrong = {}
    for bit in sorted(controls):
        if (bits >> bit & 1) != (bit in used):
            wrong[bit] = "open" if bit in used else "unexpected"
    if part.reset and (bits >> 7 & 1) != (5 not in used):
        wrong[7] = "bypass"
    failures = [f"gate.{b}.{reason}" for b, reason in wrong.items()]

    inputs = [port for port in design.ports if port not in design.truth]
    observed = {port: [] for port in design.truth}
    mismatches = {}
    for values in product((0, 1), repeat=len(inputs)):
        stimulus = dict(zip(inputs, values, strict=True))
        target, actual = stimulus.copy(), stimulus.copy()
        for output, (left, right, mask) in design.truth.items():
            target[output] = mask >> (target[left] + 2*target[right]) & 1
        for t in active:
            u, v, output = t.ports
            valid = (not any(gate in wrong for gate in t.gates)
                     and not (part.reset and output == "y" and 7 in wrong))
            if valid and actual[u] is not None and actual[v] is not None:
                actual[output] = bits >> t.rows[actual[u] + 2*actual[v]] & 1
            else:
                # A disconnected terminal is not a logic zero.
                actual[output] = None
            observed[output].append(actual[output])
            if actual[output] != target[output]:
                mismatches.setdefault(output, []).append(dict(inputs=stimulus, expected=target[output],
                                                               actual=actual[output]))
    failures.extend(f"value.{name}" for name in mismatches)
    return dict(image=image.hex(), controls=sorted(used), inputs=inputs,
                observations=observed, mismatches=mismatches), failures


def designated_fault(name, observation, failures):
    """A full truth reversal or any unrelated failure is not the criterion."""
    if name == "D2":
        return "gate.6.open" in failures and "value.z" in failures
    if name == "D5":
        return "gate.4.open" in failures and "value.z" in failures
    signal, pattern = {
        "D1": ("y", dict(a=1, b=0)), "D3": ("z", dict(a=1, b=0, c=0)),
        "D4": ("y", dict(a=1, b=0)), "D6": ("y[0]", {"a[0]": 1, "b[0]": 0}),
    }[name]
    return any(pattern.items() <= row["inputs"].items() and row["expected"] == 1 and row["actual"] == 0
               for row in observation.get("mismatches", {}).get(signal, []))


def physical_report(part, design, data, report, circuit, layout, public):
    """Cross-check the inventory and original path budgets after independent readback."""
    failures = []
    cells = circuit["cells"]
    n = len(design.truth)
    if report["resources"] != dict(input=len(design.ports)-n, output=n, lut=n):
        failures.append("resources")
    if (report["implementation"], report["part"], report["package"]) != ("native", part.part, part.package):
        failures.append("device")
    actual = {cells[p["from"]]["name"] + ">" + cells[p["to"]]["name"]: p["delay_ps"]
              for p in report["timing_analysis"]["paths"]}
    expected = {src + ">" + dst: ps for (src, dst), ps in delays(part, design).items()}
    if any(ps is None or ps > 800 for ps in actual.values()):
        failures.append("path.limit")
    elif sorted(actual.values()) != sorted(expected.values()) or (not public and actual != expected):
        failures.append("path.delay")
    if not public and report["pins"] != {k: part.pins[k] for k in design.ports}:
        failures.append("pad.identity")
    sites = data["sites"]
    placed = [sites[k] for cell, k in zip(cells, layout["sites"], strict=True) if cell["kind"] == "lut"]
    expected_seats = {f"seat{i}" for i, t in enumerate(part.tables) if t.ports[2] in design.truth}
    if len(placed) != n or {r for site in placed for r in site["resources"]} != expected_seats:
        failures.append("seat.occupancy")
    return dict(paths_ps=actual, required_ps=expected, occupied=[s["name"] for s in placed]), failures
