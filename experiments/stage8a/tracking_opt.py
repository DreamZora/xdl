"""Follow TraceLane before and after Yosys optimizations without flattening."""
from functools import cache
import json

from ..rtl_map.lowering import LANE, SITES, _check_sites, _deleted, _driver, _require, _sum_drivers
from ..syntax.verify_rtl import run

STAGES = ("before", "merged", "cleaned")


def snapshots(folder, text):
    (folder / "input.il").write_text(text)
    run(folder, "yosys", "-q", "-p",
        "read_rtlil input.il; hierarchy -check -top TraceTop; check -assert; write_json before.json; "
        "opt_merge; check -assert; write_json merged.json; "
        "opt_clean -purge; check -assert; write_json cleaned.json; write_verilog -noattr dut.v")
    return [json.loads((folder / f"{stage}.json").read_text())["modules"] for stage in STAGES]


def _bus(module, name):
    bits = module["netnames"][name]["bits"]
    _require(len(bits) == len(set(bits)) == 8 and all(type(b) is int for b in bits), name)
    return bits


def _word(lanes):
    before, merged, cleaned = lanes
    dff = _driver(cleaned, "count", "$sdff", "Q")
    for lane in lanes:
        _require(_driver(lane, "count", "$sdff", "Q") == dff, "count register")
        cell = lane["cells"][dff]
        for pin, port in (("CLK", "clk"), ("SRST", "rst")):
            _require(cell["connections"][pin] == lane["ports"][port]["bits"], pin)
        params = cell["parameters"]
        _require(int(params["CLK_POLARITY"], 2) == int(params["SRST_POLARITY"], 2) == 1
                 and params["SRST_VALUE"] == "00000000", "clock or reset polarity")
    old = _sum_drivers(before, True)
    new = _sum_drivers(merged, True)
    _require(len(set(old)) == 2 and new[0] == new[1] and new == _sum_drivers(cleaned, False)
             and set(old) & set(merged["cells"]) == {new[0]}, "two adders must merge into one")
    return dict(storage=[dff], sums=dict(before=old, after=new, shared_at="opt_merge"),
                deleted=[_deleted(*lanes)])


@cache
def _tables():
    # One Python integer per bit, one column per (count, data) pair. Do not
    # repeat the emitter's carry algorithm or depend on a particular adder.
    def bits(fn):
        values = [fn(x >> 8, x & 255) for x in range(65536)]
        return [int("".join("1" if v & (1 << bit) else "0" for v in values), 2)
                for bit in range(8)]

    return bits(lambda c, d: c), bits(lambda c, d: d), bits(lambda c, d: c + d), bits(lambda c, d: c + 1)


def _sources(lane):
    drivers = {}
    for name, cell in lane["cells"].items():
        pin = "Q" if cell["type"] == "$_SDFF_PP0_" else "Y"
        bit, = cell["connections"][pin]
        _require(type(bit) is int and bit not in drivers, f"{name}.{pin} driver")
        drivers[bit] = name
    return drivers


def _evaluate(lane):
    drivers = _sources(lane)
    count, data, total, increment = _tables()
    ones = (1 << 65536) - 1
    values = {"0": 0, "1": ones}
    values.update(zip(_bus(lane, "count"), count))
    values.update(zip(_bus(lane, "data"), data))
    visited = set()

    def evaluate(bit):
        if bit in values:
            return values[bit]
        name = drivers[bit]
        cell = lane["cells"][name]

        def arg(pin):
            source, = cell["connections"][pin]
            return evaluate(source)

        a = arg("A")
        op = cell["type"]
        if op == "$_NOT_":
            result = a ^ ones
        elif op == "$_MUX_":
            select = arg("S")
            result = (a & (ones ^ select)) | (arg("B") & select)
        else:
            b = arg("B")
            result = {"$_XOR_": a ^ b, "$_AND_": a & b, "$_OR_": a | b}[op]
        visited.add(name)
        values[bit] = result
        return result

    sums = []
    for port in ("value", "twin"):
        bits = lane["ports"][port]["bits"]
        _require([evaluate(b) for b in bits] == total, f"{port} adder truth table")
        sums.append([drivers[b] for b in bits])
    cone = visited.copy()
    storage = [drivers[b] for b in _bus(lane, "count")]
    for i, name in enumerate(storage):
        cell = lane["cells"][name]
        pins = cell["connections"]
        _require(cell["type"] == "$_SDFF_PP0_" and pins["C"] == lane["ports"]["clk"]["bits"]
                 and pins["R"] == lane["ports"]["rst"]["bits"], f"count[{i}] state")
        _require(evaluate(pins["D"][0]) == increment[i], f"count[{i}] next")
    return storage, sums, cone


def _propagate(lane, kind):
    """Find ordered scalar operands, even if the debug alias was purged."""
    by_index = []
    for a, b in zip(_bus(lane, "count"), _bus(lane, "data")):
        candidates = [name for name, cell in lane["cells"].items()
                      if cell["type"] == kind and {a, b} == {
                          cell["connections"]["A"][0], cell["connections"]["B"][0]}]
        _require(len(candidates) == 1, f"expected one {kind} after opt_merge")
        by_index.append(candidates[0])
    if "unused" in lane["netnames"]:
        drivers = _sources(lane)
        _require([drivers[b] for b in _bus(lane, "unused")] == by_index,
                 "unused result bit order")
    return by_index


def _dead_bits(merged, cleaned):
    dead = _propagate(merged, "$_OR_")
    bits = set(_bus(merged, "unused"))
    for cell in merged["cells"].values():
        for pin, ids in cell["connections"].items():
            if cell["port_directions"][pin] == "input":
                _require(bits.isdisjoint(ids), f"unused drives {pin}")
    for port in merged["ports"].values():
        _require(bits.isdisjoint(port["bits"]), "unused reaches a port")
    _require(set(cleaned["cells"]) == set(merged["cells"]) - set(dead)
             and "unused" not in cleaned["netnames"], "only unused OR gates should disappear")
    return dead


def _gates(lanes, isolated):
    before, merged, cleaned = lanes
    storage, sums, _ = _evaluate(before)
    shared_at = "emit" if sums[0] == sums[1] else "opt_merge"
    shared = _evaluate(merged)
    final = _evaluate(cleaned)
    _require(storage == shared[0] == final[0], "gate state drivers")
    _require(shared[1][0] == shared[1][1] and shared[1] == final[1], "merged outputs")
    for lane in (before, merged):
        for signal, port in (("add_a", "value"), ("add_b", "twin")):
            _require(_bus(lane, signal) == lane["ports"][port]["bits"], signal)
    result = dict(storage=storage, truth_pairs=65536,
                  sums=dict(before=sums, after=final[1], shared_at=shared_at))
    if isolated:
        dead = _dead_bits(merged, cleaned)
        _require(_propagate(before, "$_OR_") == dead, "missing initial OR gates")
        return dict(result, deleted=dead)
    for lane in (before, merged):
        # Unlike the word-level XOR, this alias has a driver per bit.
        # Compare its inputs explicitly before accepting any shared result.
        drivers = _sources(lane)
        for i, bit in enumerate(_bus(lane, "unused")):
            cell = lane["cells"][drivers[bit]]
            pins = cell["connections"]
            _require(cell["type"] == "$_XOR_" and {pins["A"][0], pins["B"][0]} == {
                _bus(lane, "count")[i], _bus(lane, "data")[i]}, f"unused[{i}] operands")
    xor = _propagate(merged, "$_XOR_")
    _require(xor == _propagate(cleaned, "$_XOR_") and set(xor) <= shared[2] & final[2],
             "lost shared propagation gates")
    return dict(result, shared_xor=xor, deleted=[])


def observe(snapshots, target, mapping, *, isolated=False):
    """Evidence is local to each module. Only names cross snapshot boundaries."""
    try:
        _require(len(snapshots) == len(STAGES), "missing stage")
        top = mapping["definitions"]["TraceTop"]
        for modules in snapshots:
            _check_sites(modules["TraceTop"], top["instances"])
        lanes = [modules[LANE] for modules in snapshots]
        info = _word(lanes) if target == "rtlil" else _gates(lanes, isolated)
        signals = mapping["definitions"][LANE]["signals"]
        selected = ("count", "add_a", "add_b", "unused")
        for name in selected:
            signal = signals[name]
            _require((signal["msb"], signal["lsb"], signal[target]["name"]) == (7, 0, name),
                     f"{name} origin")
        return dict(info, definition=LANE, instances=[f"TraceTop.{s}" for s in SITES],
                    source={k: signals[k]["source"] for k in selected},
                    count_bits={s: _bus(l, "count") for s, l in zip(STAGES, lanes)},
                    endpoints={s: snapshots[-1]["TraceTop"]["cells"][s]["connections"] for s in SITES},
                    untracked=[])
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError(f"untracked: missing {target} evidence {exc}") from exc
