"""Check the three edge returns recorded in 53315052106 against unpacked wiring."""
from collections import defaultdict

from experiments.stage181.native.connect import Replay, selectors, setting
from experiments.stage181.native.frames import unpack
from experiments.stage189.coverage.links import require

# Tile column, plane, physical hop, branches on the shared trunk, destination IDs.
EXPECTED = {
    ("toll", "hand", 11): (62, 5, (1446103, 4), (14, 28), (5, 10, 11, 12, 13)),
    ("alarm", "hand", 2): (56, 5, (1445443, 4), (1,), (6,)),
    ("alarm", "hand", 9): (56, 6, (1445446, 4), (1,), (6,)),
}


def forward_paths(routes, branches, hop, witnesses):
    """Follow every LUT fanout in the producer's route table, not just its witness."""
    outgoing = defaultdict(list)
    for index, route in enumerate(routes):
        outgoing[route["from"]].append(index)

    def follow(index, prefix):
        require(index not in prefix, ("route cycle", prefix, index))
        path = (*prefix, index)
        route = routes[index]
        if route["to_pin"] in ("I", "D"):
            yield routes[path[0]]["from"], route["to"], path
            return
        require(route["to_pin"] in ("I0", "I1") and outgoing[route["to"]], ("LUT path", path))
        for child in outgoing[route["to"]]:
            yield from follow(child, path)

    all_paths = []
    for branch in branches:
        require(routes[branch]["missing"] == [list(hop)], ("wrong missing switch", branch))
        all_paths.extend(follow(branch, ()))
    selected = [(p["from"], p["to"], tuple(p["routes"])) for p in witnesses]
    require(all(path in all_paths for path in selected), ("disconnected witness", selected))
    if len(branches) == 2:
        # Both inputs of LUT 20 reconverge on box.kind.D. Only I0 is reported.
        first = (10, 11, (14, 16, 22, 25, 42, 8))
        second = (10, 11, (14, 16, 24, 26, 42, 8))
        require(first in selected and sorted(all_paths) == sorted([*selected, second]),
                ("changed reconvergence", all_paths, selected))
    else:
        require(all_paths == selected, ("unexpected feedback branch", all_paths))
    return all_paths


def inspect(record, report, path, ioes):
    import die

    key = record["case"], record["variant"], record["seed"]
    if key not in EXPECTED:
        return None
    col, plane, hop, branches, sinks = EXPECTED[key]
    tile = (col, 65)
    field = f"IOES2.SB_IN_{plane:02}"
    bit = (65 * 82 + col) * 896 + 88 + plane - 1
    packed, _ = unpack(path / "image.bit")
    require(ioes[hop] == 2 * bit + 1 and packed[bit // 8] & (1 << (bit % 8)),
            (key, "wrong feedback setting", bit))

    view = Replay((path.parent / "replay/decoded.txt").read_text(), report["pins"])
    view.recover(record["case"])
    node, = (wire for wire in view.used if wire[2] == f"IOES.SB_IN_{plane:02}"
             and setting(*wire) == (tile, field))
    x, y, port = node
    mux, = (m for m in selectors(die.get_tile_type(x, y))[port] if m.value == 1)
    source, _ = view._origin(node)
    require(view.tiles[tile][field] == 1 and source in view.used and source[2] == mux.src
            and "ALTIN" in mux.src and mux.delay == "del_dummy", (key, source, mux))
    view.tiles[tile][field] = 0
    other, _ = view._origin(node)
    require(other != source and view.wiring.links[other][2].startswith("IOSEL.IN"),
            (key, "feedback fault undetected", other))
    view.tiles[tile][field] = 1
    require(view._origin(node)[0] == source, "feedback recovery")
    paths = [p for p in report["timing_analysis"]["paths"]
             if p["class"] in ("same_clock", "output") and p["status"] == "missing_delay"]
    require(sorted(p["to"] for p in paths) == list(sinks)
            and {p["routes"][0] for p in paths} == set(branches), (key, paths))
    expanded = forward_paths(report["timing_analysis"]["routes"], branches, hop, paths)
    return dict(bit=bit, tile=tile, field=field, source=source, rejected=other, restored=True,
                hop=hop, branches=branches, paths=paths, expanded=expanded, delay_ps=None)
