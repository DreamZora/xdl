"""Check every ideal-clock register path and each I/O bit against effective STA evidence."""
from decimal import Decimal
from pathlib import Path
import re

from ..clockpaths import sta
from ..timing.common import binary32, fs, identifier, identity, ns, require
from ..timing.constraints import Constraints
from ..timing.opensta import observation
from ..timing.sg13g2 import LIBRARY_PREFIX
from .intent import cuts


def program(report, corner, artifacts):
    pins = " ".join(f"{{{a}}} {{{b}}}" for a, b in report["resources"]["pairs"])
    body = (f"set top {identifier(report['top'])}\nset pairs {{{pins}}}\n"
            + Path(__file__).with_name("check.tcl").read_text())
    token = identity([report, corner, artifacts, body])
    return token, f'set identity {token}\nputs "BEGIN $identity"\n' + body


def effective_lines(report):
    """Independent canonical write_sdc form. Its six digits supplement full path checks."""
    def fmt(value):
        return format(Decimal(ns(value)), ".6f")

    yield "current_design " + report["top"]
    for key, c in report["clocks"].items():
        yield (f"create_clock -name {key} -period {fmt(c['period'])} "
               f"-waveform {{{fmt(c['rising'])} {fmt(c['falling'])}}} [get_ports {{{key}}}]")
    for port, b in report["ports"].items():
        leaf = f"[get_ports {{{port}}}]"
        prefix = "set_" + b["direction"] + "_delay"
        suffix = f"-clock [get_clocks {{{b['clock']}}}]"
        # OpenSTA coalesces identical min/max into one effective command.
        if fs(b["min"]) == fs(b["max"]):
            yield f"{prefix} {fmt(b['min'])} {suffix} -add_delay {leaf}"
        else:
            for mode in ("min", "max"):
                yield f"{prefix} {fmt(b[mode])} {suffix} -{mode} -add_delay {leaf}"
        if b["direction"] == "input":
            yield f"set_input_transition {fmt(report['settings']['input_transition_ns'])} {leaf}"
        else:
            yield f"set_load -pin_load {fmt(report['settings']['output_load_pf'])} {leaf}"
    for src, dst in cuts(report["chains"]):
        yield f"set_false_path -from [get_pins {{{src[:-1]}CLK}}] -to [get_pins {{{dst}}}]"


def check_effective(text, report):
    actual = [line for line in re.sub(r"\\\n\s*", " ", text).splitlines() if line and not line.startswith("#")]
    expected = list(effective_lines(report))
    require(sorted(actual) == sorted(expected), "E_SDC",
            f"different effective constraints: {sorted(set(actual) ^ set(expected))[:3]}")


def precise_field(value, scale):
    """OpenSTA 2.0.17 scales the decimal input to a float in SI, then back for SDC."""
    unit = binary32(scale)
    stored = binary32(float(ns(value)) * unit)
    return format(binary32(stored / unit), ".12f")


def check_environment(text, report):
    # A six-place readback can alias physically different float inputs.
    # Check the actual transition and capacitance of every port independently.
    lines = [line for line in text.splitlines()
             if line.startswith(("set_input_transition ", "set_load "))]
    expected = []
    settings = report["settings"]
    transition = precise_field(settings["input_transition_ns"], 1e-9)
    load = precise_field(settings["output_load_pf"], 1e-12)
    for name, port in report["ports"].items():
        command = (f"set_input_transition {transition}" if port["direction"] == "input"
                   else f"set_load -pin_load {load}")
        expected.append(f"{command} [get_ports {{{name}}}]")
    require(sorted(lines) == sorted(expected), "E_SDC",
            f"wrong high-precision I/O environment: {sorted(set(lines) ^ set(expected))[:3]}")


def constant_diagnostic(header, inventory):
    """Recognize the complete check_setup block for proved constant outputs only."""
    pins = sorted(pin for pin, row in inventory["ports"].items() if row["status"] == "constant")
    if not pins:
        return [], "", header
    count = len(pins)
    text = ("There is 1 unconstrained endpoint." if count == 1
            else f"There are {count} unconstrained endpoints.")
    lines = header.splitlines(keepends=True)
    end = 3+count
    require(len(lines) > end and lines[2] == "Warning: "+text+"\n"
            and sorted(lines[3:end]) == ["  "+pin+"\n" for pin in pins]
            and lines[end].startswith("Clock "), "E_COVERAGE", "unexpected unconstrained endpoints")
    return pins, "".join(lines[2:end]), "".join(lines[:2]+lines[end:])


def parse(log, effective, report, corner, token, precise):
    require(log.startswith(f"BEGIN {token}\n") and log.endswith(f"DONE {token}\n"),
            "E_STALE", f"{corner}: old or truncated STA run")
    header, *blocks = re.split("^CHECK ", log.removesuffix(f"DONE {token}\n"), flags=re.M)
    constants, diagnostic, header = constant_diagnostic(header, report["endpoint_inventory"])
    regs = report["resources"]["registers"]
    clocks, ports = report["clocks"], report["ports"]
    sta.read_clocks(header, clocks)
    for label, expected in [("LIB", [LIBRARY_PREFIX + corner]), ("REG", regs),
                            ("RISE", [f"{clock} {cell}" for cell, clock in regs.items()]),
                            ("PORT", [*clocks, *ports])]:
        actual = re.findall(rf"^{label} (.+)$", header, re.M)
        require(sorted(actual) == sorted(expected), "E_COVERAGE", f"{corner}: wrong {label} inventory")
    pairs = report["resources"]["pairs"]
    require(len(blocks) == 2 * len(pairs), "E_COVERAGE", f"{corner}: wrong query count")
    waived = set(cuts(report["chains"]))
    crossings = {(c["cells"][0]+"/Q", c["cells"][1]+"/D"): c for c in report["chains"]}
    delays = {pin: (row["direction"], row) for pin, row in ports.items()}
    constraints = {key: Constraints(key, (c["period"], c["rising"], c["falling"]), ports, delays, "")
                   for key, c in clocks.items()}

    def clock(pin):
        return ports[pin]["clock"] if pin in ports else regs[pin.split("/")[0]]

    points = []
    for (a, b) in pairs:
        launch, capture = clock(a), clock(b)
        for mode in ("min", "max"):
            line, _, text = blocks[len(points)].partition("\n")
            skip = (a, b) in waived
            require(line == f"{a} {b} {mode}" and (text == "MISSING\n") == skip, "E_COVERAGE",
                    f"{corner}: {a} -> {b} {mode} waived={skip}")
            point = dict(start=a, end=b, launch=launch, capture=capture, mode=mode)
            if skip:
                point["status"] = "waived"
            elif launch != capture:
                chain = crossings[a, b]
                point.update(sta.observation(text, chain, 0, a, b, mode, clocks))
            else:
                point.update(observation(text, a, b, mode, constraints[launch]))
                point["status"] = "VIOLATED" if fs(point["slack_ns"]) < 0 else "MET"
            points.append(point)
    require(not any(re.search(r"^(Warning|Error):", section, re.M) for section in [header, *blocks]),
            "E_STA", "OpenSTA diagnostic")
    check_effective(effective, report)
    check_environment(precise, report)
    observed = [p for p in points if p["status"] != "waived"]
    worst = {mode: min((p for p in observed if p["mode"] == mode), key=lambda p: fs(p["slack_ns"]))
             for mode in ("min", "max")}
    return dict(token=token, expected=len(points), observed=len(observed), waived=len(points)-len(observed),
                unconstrained=constants, diagnostic=diagnostic, missing=0,
                violations=sum(p["status"] == "VIOLATED" for p in observed), worst=worst, points=points)
