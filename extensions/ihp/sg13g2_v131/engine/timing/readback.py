"""Check effective OpenSTA 2.0.17 SDC against the project intent, per pin."""
from collections import Counter
from decimal import Decimal
import re

from .common import binary32, fs, ns, require


def precise(value, scale=1e-9):
    # OpenSTA stores the scale and the SI quantity as separate binary32s.
    unit = binary32(scale)
    stored = binary32(float(ns(value)) * unit)
    return format(binary32(stored / unit), ".12f")


def primary(name, clock, render=precise):
    period, rise, fall = (render(clock[key]) for key in ("period", "rising", "falling"))
    return (f"create_clock -name {name} -period {period} "
            f"-waveform {{{rise} {fall}}} [get_ports {{{name}}}]")


def lines(top, clocks, ports, settings, cuts, digits):
    # Retain the original six-place comparison with the exact decimal request.
    # The twelve-place comparison also confirms the values stored by OpenSTA.
    def render(value, scale=1e-9):
        return precise(value, scale) if digits == 12 else format(Decimal(ns(value)), ".6f")

    yield "current_design " + top
    for name, clock in clocks.items():
        yield primary(name, clock, render)
    for pin, budget in ports.items():
        port = f"[get_ports {{{pin}}}]"
        prefix = "set_" + budget["direction"] + "_delay"
        suffix = f"-clock [get_clocks {{{budget['clock']}}}]"
        if fs(budget["min"]) == fs(budget["max"]):
            yield f"{prefix} {render(budget['min'])} {suffix} -add_delay {port}"
        else:
            for mode in ("min", "max"):
                yield f"{prefix} {render(budget[mode])} {suffix} -{mode} -add_delay {port}"
        if budget["direction"] == "input":
            yield f"set_input_transition {render(settings['input_transition_ns'])} {port}"
        else:
            yield f"set_load -pin_load {render(settings['output_load_pf'], 1e-12)} {port}"
    for src, dst in cuts:
        yield f"set_false_path -from [get_pins {{{src[:-1]}CLK}}] -to [get_pins {{{dst}}}]"


def check(text, top, clocks, ports, settings, cuts=(), digits=12):
    actual = Counter(row for row in re.sub(r"\\\n\s*", " ", text).splitlines()
                     if row and not row.startswith("#"))
    expected = Counter(lines(top, clocks, ports, settings, cuts, digits))
    require(actual == expected, "E_SDC",
            f"{digits}-digit effective constraints differ: "
            f"missing {sorted((expected-actual).elements())[:3]}, "
            f"unexpected {sorted((actual-expected).elements())[:3]}")
