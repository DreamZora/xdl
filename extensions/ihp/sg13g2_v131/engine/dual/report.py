"""Check every ideal-clock register path and each I/O bit against effective STA evidence."""
from pathlib import Path
import re

from ..clockpaths import sta
from ..timing import readback
from ..timing.common import fs, identifier, identity, require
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
    for text, digits in ((effective, 6), (precise, 12)):
        readback.check(text, report["top"], clocks, ports, report["settings"], cuts(report["chains"]), digits)
    observed = [p for p in points if p["status"] != "waived"]
    worst = {mode: min((p for p in observed if p["mode"] == mode), key=lambda p: fs(p["slack_ns"]))
             for mode in ("min", "max")}
    return dict(token=token, expected=len(points), observed=len(observed), waived=len(points)-len(observed),
                unconstrained=constants, diagnostic=diagnostic, missing=0,
                violations=sum(p["status"] == "VIOLATED" for p in observed), worst=worst, points=points)
