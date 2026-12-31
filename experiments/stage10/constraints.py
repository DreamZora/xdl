"""Lower the supported Timing IR subset, never infer a missing I/O budget."""
from decimal import Decimal
from fractions import Fraction
import re

from . import WIDTHS


def ns(value):
    """Reject any precision loss at the six-decimal report boundary."""
    exact = Fraction(value)
    if (exact * 10**6).denominator != 1:
        raise ValueError(f"precision loss in {value} ns")
    return format(Decimal(exact.numerator) / Decimal(exact.denominator), "f")


def emit(timing, dialect, edges):
    if dialect not in ("sdc", "xdc"):
        raise ValueError(f"unknown dialect {dialect}")
    if (timing["format"] != "xumi-timing-v1" or timing["scenario"] != "default"
            or timing["unconstrained_io"] or timing["unconstrained_clocks"]
            or timing["exceptions"] or timing["clock_bindings"] or len(timing["clocks"]) != 1):
        raise ValueError("expected one fully constrained clock and no exceptions or child bindings")
    clock, = timing["clocks"]
    name = clock["port"]
    if not re.fullmatch(r"[a-zA-Z_]\w*", name, re.ASCII) or clock["bit"] != 0:
        raise ValueError("expected a scalar clock identifier")
    period, rise, fall = (ns(clock[k+"_ns"]) for k in ("period", "rise", "fall"))
    if not 0 <= Fraction(rise) < Fraction(fall) < Fraction(period):
        raise ValueError("invalid waveform")
    lines = [f"create_clock -name {name} -period {period} -waveform {{{rise} {fall}}} [get_ports {{{name}}}]"]
    ref = name if dialect == "sdc" else f"[get_clocks {{{name}}}]"
    seen = set()
    for item in timing["io_budgets"]:
        port, edge = item["port"], item["edge"]
        if edge not in edges or edge != "rising":
            raise ValueError(f"{port}: unsupported {edge} reference edge")
        direction = "output" if port == "sum" else "input"
        if (port in seen or WIDTHS.get(port) != item["width"] or item["direction"] != direction
                or item["clock"] != name or Fraction(item["min_ns"]) > Fraction(item["max_ns"])):
            raise ValueError(f"{port}: duplicate or invalid I/O budget")
        seen.add(port)
        for bit in range(item["width"]):
            for mode in ("min", "max"):
                value = ns(item[mode + "_ns"])
                obj = f"[get_ports {{{port}[{bit}]}}]"
                lines.append(f"set_{direction}_delay -clock {ref} -{mode} {value} {obj}")
    if seen != WIDTHS.keys():
        raise ValueError(f"missing I/O budgets: {sorted(WIDTHS.keys() - seen)}")
    return "\n".join(lines) + "\n"
