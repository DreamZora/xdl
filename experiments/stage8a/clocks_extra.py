"""Explicit edges for the independent-release and reset-free RTL test circuits."""
from ..stage6b.cases import _case


def fixtures(work):
    # The same cases as tests/clock_rtl.rs with non-keyword bench inputs and a
    # separate output for observing when the source leaves reset.
    (work / "pin.xum").write_text("""module Pin(in clk: clock, in a: bit @async, out y: bit @sys) {
    domain sys = rising(clk) reset none
    sync sys {
        sync_level logic = a
        drive y = logic
    }
}
""")
    yield _case("pin", "Pin", "clk a", "y", (
        ("11", "x"), ("01", "x"), ("11", "x"), ("10", "x"), ("00", "x"),
        ("10", "1"), ("00", "1"), ("11", "0"), ("01", "0"), ("11", "1"),
    ), work)

    (work / "shared.xum").write_text("""module SharedReset(
    in clk: clock, in rst: reset, in a: bit @p, out held: bit @p, out y: bit @n
) {
    domain p = rising(clk) reset async_sync high(rst)
    domain n = falling(clk) reset async_sync high(rst)
    sync p {
        reg q: bit = 0
        next q = a
        drive held = q
    }
    sync n {
        sync_level seen = q
        drive y = seen
    }
}
""")
    # Release while low, then while high. Each side must count its own two
    # edges. The first release edge on the falling side comes first in run 2.
    yield _case("shared", "SharedReset", "clk rst a", "held y", (
        ("001", "xx"), ("011", "00"), ("001", "00"),
        ("101", "00"), ("001", "00"), ("101", "00"), ("001", "00"),
        ("101", "10"), ("001", "10"), ("101", "10"), ("001", "11"),
        ("011", "00"), ("111", "00"), ("101", "00"),
        ("001", "00"), ("101", "00"), ("001", "00"), ("101", "00"),
        ("001", "00"), ("101", "10"), ("001", "10"), ("101", "10"),
        ("001", "11"), ("011", "00"),
    ), work)
