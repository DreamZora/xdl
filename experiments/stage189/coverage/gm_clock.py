"""Compare CCGM1A1 clock taps with DS1001 (December 2026), tables 2.75–2.76."""
from collections import Counter

from .cells import bounds
from .links import require


SB = "del_GLBOUT_sb_big"
IO = "del_GLBOUT_IO_SEL"
RAM = "del_dummy"
BRIDGE = "del_special_RAM_I"


def _switches():
    # The corners are additional taps; two directions may share a coordinate.
    edges = (
        [(-1, -1)] + [(2 - y % 4, y) for y in range(131)],
        [(-1, -1)] + [(x, 2 - x % 4) for x in range(163)],
        [(159, -1)] + [(162 - y % 4, y) for y in range(131)],
        [(-1, 127)] + [(x, 130 - x % 4) for x in range(163)],
    )
    return {(x, y, f"SB_BIG.P{plane:02}.D7_{side}_CLK"): SB
            for side, points in enumerate(edges, 1)
            for x, y in points for plane in (1, 5, 9)}


def _destinations(part, source):
    wires = part.get_connections_for(*source)
    require(wires and not wires[0].endpoint and
            (wires[0].x, wires[0].y, wires[0].name) == source, ("clock driver", source))
    result = {}
    for wire in wires[1:]:
        point = wire.x, wire.y, wire.name
        require(wire.endpoint and point not in result, ("repeated clock endpoint", point))
        result[point] = wire.delay
    return result


def _compare(actual, expected):
    if actual.keys() != expected.keys():
        extra = actual.keys() - expected.keys()
        lost = expected.keys() - actual.keys()
        raise ValueError(("clock destination", min(extra, default=None), min(lost, default=None)))
    for point, delay in actual.items():
        require(delay == expected[point], ("clock category", point, delay, expected[point]))


def _controls(actual, expected):
    # Perturb a copy of the source graph, not the reference or speed tables.
    bad = actual.copy()
    wrong = (-1, -1, "SB_BIG.P02.D7_1_CLK")
    bad[wrong] = bad.pop((-1, -1, "SB_BIG.P01.D7_1_CLK"))
    corrupt = [("clock destination", bad)]
    ram = (33, 1, "RAM.CLOCK1")
    for delay in (SB, IO, BRIDGE):
        corrupt.append(("clock category", actual | {ram: delay}))
    rejected = []
    for reason, sample in corrupt:
        try:
            _compare(sample, expected)
        except ValueError as error:
            require(error.args[0][0] == reason, error)
            rejected.append(error.args[0])
        else:
            raise ValueError(("missed clock fault", reason))
    _compare(actual, expected)
    return rejected


def check(tables):
    """Trace the fanout of GLB0 without expanding the main routing graph."""
    import chip
    import die

    require(chip.get_version() == 1.15, "clock database revision")
    require(set(tables) == {"best_spd", "worst_spd"}, "clock timing corners")
    part = die.Die("1A", 0, 0)
    part.global_mesh()
    # IOSEL and RAM clock inputs are created outside global_mesh(). Keep
    # their original endpoint classes, including the implicit dummy value.
    pads = {}
    for y in range(-2, die.max_row() + 1):
        for x in range(-2, die.max_col() + 1):
            if die.is_edge_io(x, y):
                part.create_io(x, y)
            if die.is_gpio(x, y):
                pads[x, y, "IOSEL.CLOCK1"] = IO
            if die.is_ram_u(x, y):
                part.create_ram(x, y)
    ram = {(33 + 32 * m, 1 + 16 * n, "RAM.CLOCK1"): RAM for m in range(4) for n in range(8)}
    switches = _switches()
    require((len(switches), len(pads), len(ram)) == (1776, 162, 32), "CCGM1A1 clock inventory")
    expected = switches | pads | ram
    actual = _destinations(part, (die.PLL_X_POS, die.PLL_Y_POS, "GLBOUT.GLB0"))

    # Table 2.76 describes global pickup inside the array. Peppercorn
    # represents its endpoints with RAM output wires, not direct GLB0 edges.
    bridges = {}
    for x, y, _ in ram:
        for lane, dx, side in ((1, -3, "A"), (2, 2, "B")):
            point = x + dx, y + 10, f"CPE.RAM_I{lane}"
            source = x, y, f"RAM.CLOCK{side}[1]"
            _compare(_destinations(part, source), {point: BRIDGE})
            bridges[point] = source
    require(len(bridges) == 64, "CPE pickup collision")
    _compare(actual, expected)
    rejected = _controls(actual, expected)

    # A class in the database is not evidence of a complete path. Resolve
    # each characterized span independently; do not convert dummy to 0 ps.
    return dict(
        driver="GLBOUT.GLB0",
        sb_big=dict(count=len(switches), delay=SB, planes=[1, 5, 9],
                    by_input=Counter(pin.split(".")[2] for _, _, pin in switches)),
        iosel=dict(count=len(pads), pin="CLOCK1", delay=IO),
        ram=dict(count=len(ram), pin="CLOCK1", delay=RAM, tap_ps=None),
        cpe=dict(endpoints=len(bridges), direct_from_glb0=len(bridges.keys() & actual.keys()),
                 via_ram_output=len(bridges), delay=BRIDGE, upstream_delay_ps=None,
                 source_by_pin={dst[2]: src[2] for dst, src in bridges.items()}),
        corners={corner: {key: bounds(table, key) for key in (SB, IO, BRIDGE)}
                 for corner, table in tables.items()},
        rejected=rejected, restored=True,
    )
