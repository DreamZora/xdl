"""Independent launch-to-capture traversal, including incomplete witnesses."""
from collections import Counter
from .links import require

STATE = {"dff", "ram_hold_2048x10"}


def series(a, b):
    if a is not None and b is not None:
        return [a[0] + b[0], a[1] + b[1]]


def margins(period, launch, capture, data, setup, hold):
    if launch is None or capture is None or data is None:
        return None, None
    # Calculate from absolute pin events, not from a target's ideal estimate.
    latest = launch[1] + data[1]
    earliest = launch[0] + data[0]
    required = None if setup is None else period + capture[0] - setup - latest
    retained = None if hold is None else earliest - capture[1] - hold
    return required, retained


def check_witnesses():
    args = (100, [5, 20], [10, 19], [11, 49], 12, -1)
    require(margins(*args) == (29, -2), "incorrect absolute capture budget")
    require(margins(*args[:-1], None) == (29, None), "hold gap lost")
    require(margins(100, None, *args[2:]) == (None, None), "ideal fallback")
    require(margins(*args) == (29, -2), "failed to restore the original limits")


def evaluate(design, library, routes, period):
    """Exhaust the real registered cones on these small, fixed workloads.

    Don't follow the implementation's earlier 'critical' witness: a different
    launcher or reconvergent path can be critical for hold.
    """
    by_pin = {(r["to"], r["to_pin"]): i for i, r in enumerate(routes)}
    insertions = {}
    for i, cell in enumerate(design):
        if cell["kind"] not in STATE:
            continue
        clock = routes[by_pin[i, "CLK"]]
        pad = clock["from"]
        require(design[pad]["kind"] == "clock" and design[pad]["name"] == "clk", "wrong clock")
        source = library[pad]["comb"].get("PAD", {}).get(clock["from_pin"])
        insertions[i] = series(source, clock["ps"])

    def cone(index, pin, stack):
        step = by_pin[index, pin]
        require(step not in stack, "cyclic data path")
        active = (step, *stack)
        link = routes[step]
        upstream, output = link["from"], link["from_pin"]
        cell = design[upstream]
        model = library[upstream]
        if cell["kind"] in STATE:
            yield upstream, series(model["tcq"].get(output), link["ps"]), active
        elif cell["kind"] == "lut":
            for port in cell["inputs"]:
                arc = model["comb"].get(port, {}).get(output)
                for origin, data, branch in cone(upstream, port, active):
                    yield origin, series(data, series(arc, link["ps"])), branch
        elif cell["kind"] != "input":
            raise ValueError(f"unsupported combinational source at {upstream}")

    internal = []
    for sink in insertions:
        for pin in design[sink]["inputs"].keys() - {"CLK"}:
            model = library[sink]
            setup, hold = (model[k].get(pin) for k in ("setup", "hold"))
            row = dict(to=sink, to_pin=pin, paths=0, setup_ps=None, hold_ps=None,
                       missing_setup=False, missing_hold=False)
            for source, data, hops in cone(sink, pin, ()):
                row["paths"] += 1
                times = margins(period, insertions[source], insertions[sink], data, setup, hold)
                for kind, value in zip(("setup", "hold"), times, strict=True):
                    key = kind + "_ps"
                    if value is None:
                        row["missing_" + kind] = True
                        row.setdefault("gap_routes", hops)
                    elif row[key] is None or value < row[key]:
                        row[key] = value
                        row[kind + "_routes"] = hops
            if row["paths"]:
                internal.append(row)
    internal.sort(key=lambda row: (row["to"], row["to_pin"]))
    summary = {}
    for kind in ("setup", "hold"):
        margins_ps = [r[kind + "_ps"] for r in internal if r[kind + "_ps"] is not None]
        summary[kind] = dict(
            known=len(margins_ps), negative=sum(n < 0 for n in margins_ps),
            missing=sum(r["missing_" + kind] for r in internal),
            worst_known_ps=min(margins_ps, default=None),
        )
    gaps = Counter(gap for route in routes for _, gap in route["missing"])
    return dict(internal=internal, clock_insertions_ps=insertions, summary=summary,
                missing_steps=dict(gaps), pulse_checks="unverified", signoff="incomplete")
