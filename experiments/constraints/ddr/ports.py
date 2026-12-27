"""Preserve a separate reference edge, data transition and bound per physical port."""
from fractions import Fraction
from itertools import product
from pathlib import Path
import tomllib

from ...stage10.constraints import emit, ns

BOARD = Path(__file__).with_name("board.toml")
CONFIG = tomllib.loads(BOARD.read_text())
PORTS = {f"{port}[{i}]": f"{reg}[{i}]" for port, reg, n in
         [("lhs", "left", 4), ("rhs", "right", 4), ("sum", "total", 5)] for i in range(n)}
AXES = tuple(product(("rise", "fall"), ("rise", "fall"), ("min", "max")))
SCENES = ("both", "overwrite", "missing", "wrong_edge", "wrong_budget", "tight")


def expected():
    # Deliberately independent of the exporter, Clock IR and Tcl objects.
    values = {}
    for port in PORTS:
        base = (-50, 150) if port.startswith("sum") else (100, 200)
        offset = (16, 2) if port.startswith("sum") else (21, 3)
        for ref, transition, check in AXES:
            ps = base[check == "max"] + (ref == "fall") * offset[0] + (transition == "fall") * offset[1]
            values[port, ref, transition, check] = ps
    return values


def fmt(ps):
    return ns(Fraction(ps, 1000))


def design(timing, scene):
    if scene not in SCENES:
        raise ValueError(scene)
    clock = emit(timing, "sdc", ["rising"]).splitlines()[0]
    lines = [clock, "set_input_transition 0.1 [get_ports {lhs[*] rhs[*]}]"]
    for i, load in enumerate(CONFIG["sum"]["load_ff"]):
        lines.append(f"set_load {fmt(load)} [get_ports {{sum[{i}]}}]")
    for item in timing["io_budgets"]:
        kind = item["direction"]
        for bit in range(item["width"]):
            name = f"{item['port']}[{bit}]"
            for ref, transition, check in AXES:
                ps = Fraction(item[check+"_ns"]) * 1000
                if ref == "fall":
                    ps += CONFIG["reference_fall"][kind]
                if transition == "fall":
                    ps += CONFIG["data_fall"][kind]
                key = (name, ref, transition, check)
                if scene == "missing" and key[:3] == ("sum[4]", "fall", "fall"):
                    continue
                if scene == "wrong_edge" and key == ("rhs[2]", "fall", "rise", "max"):
                    ref = "rise"
                if scene == "wrong_budget" and key == ("sum[1]", "rise", "fall", "min"):
                    ps = -ps
                if scene == "tight" and key == ("sum[4]", "rise", "rise", "min"):
                    ps = -900
                edge = " -clock_fall" if ref == "fall" else ""
                append = "" if scene == "overwrite" and ref == "fall" else " -add_delay"
                lines.append(f"set_{kind}_delay -clock clk{edge} -{transition} -{check}{append} "
                             f"{fmt(ps)} [get_ports {{{name}}}]")
    return "\n".join(lines)+"\n"


def endpoints(mapping):
    aliases = mapping["aliases"]
    if set(aliases) != set(PORTS.values()):
        raise ValueError("incomplete register binding")
    return {port: aliases[reg]["launch" if port.startswith("sum") else "capture"]
            for port, reg in PORTS.items()}
