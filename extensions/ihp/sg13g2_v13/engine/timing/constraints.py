"""Lower verified Timing IR to canonical SDC, with a budget per physical bit."""

from dataclasses import dataclass
from decimal import Decimal

from . import identifier, ns, require


@dataclass(frozen=True)
class Constraints:
    clock: str
    waveform: tuple[str, str, str]
    ports: dict
    delays: dict
    sdc: str


def lower(meta, graph, tool):
    top, timing = identifier(meta["top"]), meta["timing"]
    require(timing["format"] == "xumi-timing-v1" and timing["level"] == "L0"
            and timing["instance"] == top and timing["scenario"] == "default"
            and not timing["exceptions"] and timing["sta"] == "not_run",
            "E_UNSUPPORTED", f"{top}: expected default L0 constraints without exceptions")
    require(len(timing["clocks"]) == 1 and not timing["unconstrained_clocks"],
            "E_CLOCK", f"{top}: expected one primary clock, got {timing['clocks']}")
    root, = timing["clocks"]
    clock = identifier(root["port"])
    wave = tuple(ns(root[key+"_ns"]) for key in ("period", "rise", "fall"))
    period, rise, fall = map(Decimal, wave)
    require(root["bit"] == 0 and 0 <= rise < fall < period,
            "E_CLOCK", f"{top}.{clock}: invalid waveform {wave}")
    bindings = {b["instance"]: b["port"] for b in timing["clock_bindings"]}
    require(len(bindings) == len(timing["clock_bindings"])
            and all(b["root_port"] == clock for b in timing["clock_bindings"]),
            "E_CLOCK", "duplicate binding or unrelated clock")
    definitions = graph.get("definitions", {top: graph})
    for path, key in meta["paths"].items():
        unit = definitions[key]
        require(not unit.get("latch") and not unit.get("sync_level"), "E_UNSUPPORTED",
                f"{path}: latches and synchronizers require a separate timing model")
        for domain in unit.get("domains", {}).values():
            expected = clock if path == top else bindings.get(path)
            require(domain["clock"] == expected and domain["edge"] == "rising" and domain["reset"] is None,
                    "E_UNSUPPORTED", f"{unit['source']}:{domain['at']['line']} {path}: "
                    f"expected rising({expected}) reset none, got {domain}")
    require(not timing["unconstrained_io"], "E_BUDGET",
            f"{top}: missing min/max for {timing['unconstrained_io']}")
    signals = meta["definitions"][top]["signals"]
    ports = {identifier(k): (s["role"], s["msb"]+1) for k, s in signals.items()
             if s["role"] in ("input", "output")}
    require(ports.get(clock) == ("input", 1) and signals[clock]["usage"] == "clock",
            "E_CLOCK", f"{top}.{clock}: expected scalar input clock")
    lines = [f"create_clock -name {clock} -period {wave[0]} -waveform {{{wave[1]} {wave[2]}}} "
             f"[get_ports {{{clock}}}]"]
    delays, seen = {}, {clock}
    for io in timing["io_budgets"]:
        name = io["port"]
        direction, width = io["direction"], io["width"]
        require(name not in seen and ports.get(name) == (direction, width)
                and io["edge"] == "rising" and io["clock"] == clock,
                "E_BUDGET", f"{top}.{name}: duplicate, wrong port, clock or edge in {io}")
        seen.add(name)
        values = {mode: ns(io[mode+"_ns"]) for mode in ("min", "max")}
        require(Decimal(values["min"]) <= Decimal(values["max"]), "E_BUDGET", f"{name}: {values}")
        for index in range(width):
            pin = name if width == 1 else f"{name}[{index}]"
            delays[pin] = (direction, values)
            for mode, value in values.items():
                lines.append(f"set_{direction}_delay -clock {clock} -{mode} {value} [get_ports {{{pin}}}]")
    require(seen == ports.keys(), "E_BUDGET", f"{top}: missing {sorted(ports.keys()-seen)}")
    for direction, key, command in (("input", "input_transition_ns", "set_input_transition"),
                                    ("output", "output_load_pf", "set_load")):
        value = ns(tool[key])
        require(Decimal(value) >= 0, "E_TOOLCHAIN", f"negative {key}")
        pins = [pin for pin, (role, _) in delays.items() if role == direction]
        if pins:
            lines.append(f"{command} {value} [get_ports {{{' '.join(pins)}}}]")
    return Constraints(clock, wave, ports, delays, "\n".join(lines)+"\n")
