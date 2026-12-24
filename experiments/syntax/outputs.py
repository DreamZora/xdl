"""Dispatch after checking the hardware graph. File extensions never select a target."""

DIALECTS = ("rtl", "sv", "v")
TARGETS = DIALECTS


def emit(design, *, target, symbol=None, simulation=False):
    if target in DIALECTS:
        from .systemverilog import emit as render
        dialect = "sv" if target == "rtl" else target
        return render(design, target=dialect, simulation=simulation, symbol=symbol)
    design.at.error("E_TARGET", f"unknown output target {target!r}")
