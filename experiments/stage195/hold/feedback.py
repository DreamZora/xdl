"""Check the three edge returns recorded in 53315052106 against unpacked wiring."""
from experiments.stage181.native.connect import Replay, selectors, setting
from experiments.stage181.native.frames import unpack
from experiments.stage189.coverage.links import require

# Tile column, plane, physical hop, branches on the shared trunk, destination IDs.
EXPECTED = {
    ("toll", "hand", 11): (62, 5, (1446103, 4), (14, 28), (5, 10, 11, 12, 13)),
    ("alarm", "hand", 2): (56, 5, (1445443, 4), (1,), (6,)),
    ("alarm", "hand", 9): (56, 6, (1445446, 4), (1,), (6,)),
}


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
    return dict(bit=bit, tile=tile, field=field, source=source, rejected=other, restored=True,
                hop=hop, branches=branches, paths=paths, delay_ps=None)
