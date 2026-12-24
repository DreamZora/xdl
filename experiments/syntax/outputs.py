"""Dispatch after checking the hardware graph. File extensions never select a target."""

DIALECTS = ("rtl", "sv", "v")
INTERMEDIATE = ("rtlil",)
TARGETS = DIALECTS + INTERMEDIATE


def emit(design, *, target, symbol=None, simulation=False):
    if target in DIALECTS:
        from .systemverilog import emit as render
        dialect = "sv" if target == "rtl" else target
        return render(design, target=dialect, simulation=simulation, symbol=symbol)
    if target not in INTERMEDIATE:
        design.at.error("E_TARGET", f"unknown output target {target!r}")
    if simulation:
        design.at.error("E_TARGET", "simulation-only RTL requires an RTL dialect")
    from .rtlil import emit as lower
    return lower(design, symbol=symbol)
