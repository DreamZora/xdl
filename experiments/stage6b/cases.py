"""Hand-written observations after each input change, independent of either compiler.

Columns follow the port lists below, left to right. An x requires an unknown
output. Clocks start at the first row's levels, without any initial edge.
"""
from dataclasses import dataclass
from pathlib import Path

CLOCKS = Path(__file__).resolve().parents[2] / "examples/clocks"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@dataclass(frozen=True)
class Case:
    name: str
    source: Path
    top: str
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    events: tuple[tuple[dict[str, int], dict[str, int | None]], ...]


def _case(name, top, inputs, outputs, rows, directory=CLOCKS):
    inputs, outputs = tuple(inputs.split()), tuple(outputs.split())
    events = []
    for bits, expected in rows:
        stimulus = dict(zip(inputs, map(int, bits), strict=True))
        values = (None if bit == "x" else int(bit) for bit in expected)
        events.append((stimulus, dict(zip(outputs, values, strict=True))))
    return Case(name, directory / f"{name}.xdl", top, inputs, outputs, tuple(events))


# clk rst_n enable d -> rising, falling, both (one output per design)
_EDGES = (
    ("0001", "xxx"),
    ("1001", "0x0"),
    ("0001", "000"),
    ("0111", "000"),
    ("1111", "101"),
    ("1110", "101"),
    ("0110", "100"),
    ("0111", "100"),
    ("1111", "101"),
    ("0111", "111"),
    ("0100", "111"),  # disabled, both edges must hold
    ("1100", "111"),
    ("0100", "111"),
    ("0000", "111"),  # reset while disabled waits for the relevant edge
    ("1000", "010"),
    ("0000", "000"),
)

# gate d -> transparent high, transparent low
_LATCHES = (
    ("00", "x0"),
    ("01", "x1"),
    ("11", "11"),
    ("10", "01"),
    ("11", "11"),
    ("01", "11"),
    ("00", "10"),
    ("10", "00"),
)

# clk a b -> a_q b_q. No reset, and the initial high is not a rising edge.
_PHASES = (
    ("111", "xx"),
    ("011", "x1"),
    ("010", "x1"),
    ("110", "11"),
    ("100", "11"),
    ("000", "10"),
    ("001", "10"),
    ("101", "00"),
    ("001", "01"),
)

# clk_src clk_dst rst_src rst_dst_n data_in -> held_out seen_out
_LEVEL = (
    ("01111", "xx"),
    ("01101", "x0"),  # asynchronous assertion before any clock moves
    ("11101", "00"),
    ("01101", "00"),
    ("01001", "00"),
    ("11001", "10"),
    ("11011", "10"),  # release request
    ("10011", "10"),  # falling edge 1
    ("11011", "10"),
    ("10011", "10"),  # falling edge 2 completes reset release
    ("11011", "10"),
    ("10011", "10"),  # falling edge 3 samples 1
    ("11011", "10"),
    ("10011", "11"),  # falling edge 4 delivers 1
    ("10010", "11"),
    ("01010", "11"),
    ("10010", "01"),  # simultaneous active edges sample the old held=1
    ("11010", "01"),
    ("10010", "01"),  # using new held=0 above would change this to 00
    ("11010", "01"),
    ("10010", "00"),
    ("00010", "00"),  # pulse entirely between destination edges
    ("00011", "00"),
    ("10011", "10"),
    ("00011", "10"),
    ("00010", "10"),
    ("10010", "00"),
    ("11010", "00"),
    ("10010", "00"),
    ("11010", "00"),
    ("10010", "00"),
    ("00010", "00"),
    ("00011", "00"),
    ("10011", "10"),
    ("11011", "10"),
    ("10011", "10"),
    ("11011", "10"),
    ("10011", "11"),
    ("10001", "10"),  # stopped destination loses the 1 immediately
    ("10011", "10"),
    ("11011", "10"),
    ("10011", "10"),
    ("10001", "10"),  # interrupt release after one falling edge
    ("10011", "10"),
    ("11011", "10"),
    ("10011", "10"),
    ("11011", "10"),
    ("10011", "10"),
    ("11011", "10"),
    ("10011", "10"),
    ("11011", "10"),
    ("10011", "11"),
    ("10111", "11"),  # source reset waits for rising edge
    ("00111", "11"),
    ("10111", "01"),
    ("11111", "01"),
    ("10111", "01"),
    ("11111", "01"),
    ("10111", "00"),
)

# clk rst d -> q. Plain asynchronous reset has no release pipeline.
_ASYNC_HIGH = (
    ("010", "1"),  # asserted in first sample
    ("110", "1"),
    ("100", "1"),
    ("000", "1"),
    ("100", "0"),
    ("110", "1"),  # assertion without a clock
    ("010", "1"),
    ("000", "1"),
    ("100", "0"),
)
_ASYNC_LOW = (
    ("111", "x"),
    ("101", "0"),
    ("001", "0"),
    ("011", "0"),
    ("111", "0"),
    ("011", "1"),
    ("001", "0"),
    ("011", "0"),
    ("111", "0"),
    ("011", "1"),
)

_BRIDGE = ("LevelBridge", "clk_src clk_dst rst_src rst_dst_n data_in", "held_out seen_out", _LEVEL)

CASES = (
    *(_case(name, "EdgeSample", "clk rst_n enable d", "q",
            ((bits, values[i]) for bits, values in _EDGES))
      for i, name in enumerate(("rising", "falling", "both"))),
    *(_case(name, "Transparent", "gate d", "q", ((bits, values[i]) for bits, values in _LATCHES))
      for i, name in enumerate(("high", "low"))),
    _case("phases", "TwoPhases", "clk a b", "a_q b_q", _PHASES),
    _case("level", *_BRIDGE),
    _case("async_high", "AsyncSample", "clk rst d", "q", _ASYNC_HIGH, FIXTURES),
    _case("async_low", "AsyncSample", "clk rst d", "q", _ASYNC_LOW, FIXTURES),
    _case("level_reversed", *_BRIDGE, FIXTURES),
)
