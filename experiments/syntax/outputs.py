"""Dispatch after checking the hardware graph. File extensions never select a target."""

DIALECTS = ("rtl", "sv", "v")
INTERMEDIATE = ("rtlil", "gates")
TARGETS = DIALECTS + INTERMEDIATE


def emit(design, *, target, symbol=None, simulation=False, source=None, comments=True):
    if target in DIALECTS:
        from .systemverilog import emit as render
        dialect = "sv" if target == "rtl" else target
        return render(design, target=dialect, simulation=simulation, symbol=symbol,
                      source=source, comments=comments)
    if target not in INTERMEDIATE:
        design.at.error("E_TARGET", f"unknown output target {target!r}")
    if simulation:
        design.at.error("E_TARGET", "simulation-only RTL requires an RTL dialect")
    if target == "rtlil":
        from .rtlil import emit as lower
    else:
        from .gates import emit as lower
    return lower(design, symbol=symbol)
