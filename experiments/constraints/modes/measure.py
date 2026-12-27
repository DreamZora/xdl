"""Run real OpenSTA sessions. Read timing from full paths, not requested selectors."""
from decimal import Decimal
import re
from typing import NamedTuple
from time import perf_counter_ns

from ...project_manifest.__main__ import digest as identity
from ...stage7d.measure import digest
from ...stage10 import WIDTHS
from ...stage10.analyze import endpoints
from ...syntax.verify_rtl import run
from . import CORNERS, CHECKS, HERE, LIMITS, require

PROBE = HERE / "measure.tcl"


class Point(NamedTuple):
    arrival: int
    required: int
    slack: int
    corner: str


def fs(number):
    scaled = Decimal(number)*1_000_000
    require(scaled == int(scaled), "sub-femtosecond report")
    return int(scaled)


def observation(text, start, finish, kind, tag, mode, multi):
    require(text.startswith(f"OBSERVED {start} {finish}\n"), "wrong observed pins")
    for title, pin in (("Startpoint", start), ("Endpoint", finish)):
        require(re.findall(rf"^{title}: (\S+)", text, re.M) == [pin.split("/")[0]], f"wrong {title}")
    require(f"Path Group: clk\nPath Type: {kind}\n" in text, "wrong check or clock")
    angles = re.findall(r"^Corner: (\S+)$", text, re.M)
    if multi:
        require(len(angles) == 1 and angles[0] in CORNERS, "unknown or missing corner")
        require(tag == "worst" or angles == [tag], "wrong corner selected")
        corner, = angles
    else:
        require(not angles, "unexpected extra corner")
        corner = tag
    period, out_min = LIMITS[mode]
    edges = re.findall(r"^\s*(-?[\d.]+)\s+-?[\d.]+\s+clock clk \(rise edge\)$", text, re.M)
    require(list(map(fs, edges)) == [0, 0 if kind == "min" else period*1_000_000], "wrong edges")
    require(text.count("clock network delay (ideal)") == 2, "non-ideal clock")
    for direction, role, value in (("input", start, 100_000 if kind == "min" else 200_000),
                                   ("output", finish, -out_min if kind == "min" else -150_000)):
        pattern = rf"^\s*(-?[\d.]+)\s+-?[\d.]+(?:\s+[v^])?\s+{direction} external delay$"
        observed = list(map(fs, re.findall(pattern, text, re.M)))
        require(observed == ([value] if "/" not in role else []), f"wrong {direction} budget: {role}")
    # In the summary one term changes sign. The first occurrence is the
    # physical time, used for the independent min/max slack computation.
    times = []
    for label in ("arrival", "required"):
        first, second = map(fs, re.findall(rf"^\s*(-?[\d.]+)\s+data {label} time$", text, re.M))
        require(second == (-first if label == "arrival" else first),
                f"wrong {label} summary")
        times.append(first)
    arrival, required = times
    (value, flag), = re.findall(r"^\s*(-?[\d.]+)\s+slack \((\w+)\)$", text, re.M)
    slack = fs(value)
    actual = required-arrival if kind == "max" else arrival-required
    require(abs(slack-actual) <= 2 and flag == ("MET" if slack >= 0 else "VIOLATED"), "wrong slack")
    return Point(arrival, required, slack, corner)


def parse(log, token, aliases, mode, bindings, queries):
    require(log.startswith(f"BEGIN {token}\n") and log.endswith(f"DONE {token}\n"), "wrong report identity")
    require("Warning:" not in log and "Error:" not in log, "OpenSTA diagnostic")
    header, *sections = re.split(r"^VIEW ", log.split("DONE ")[0], flags=re.M)
    period, _ = LIMITS[mode]
    require(re.findall(r"^CLOCK (\S+) ([\d.]+)$", header, re.M) == [("clk", f"{period:.6f}")],
            "wrong clock period")
    wave, = re.findall(r"^clk\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)$", header, re.M)
    require(list(map(Decimal, wave)) == [period, 0, Decimal(period)/2], "wrong waveform")
    cells = [v["cell"] for v in aliases.values()]
    ports = ["clk"] + [f"{p}[{i}]" for p, width in WIDTHS.items() for i in range(width)]
    libraries = ["sg13g2_stdcell_"+v for v in bindings.values()]
    for label, expected in (("LIB", libraries), ("REG", cells), ("RISE", cells), ("PORT", ports)):
        found = re.findall(rf"^{label} (\S+)$", header, re.M)
        require(sorted(found) == sorted(expected), f"{label} mismatch")
    result = {}
    physical = endpoints(aliases)
    for tag, section in zip(queries, sections, strict=True):
        require(section.endswith(f"ENDVIEW {tag}\n"), "incomplete view")
        name, *blocks = section.removesuffix(f"ENDVIEW {tag}\n").split("CHECK ")
        require(name == tag+"\n" and tag not in result, "duplicate or incorrect view")
        result[tag] = points = {}
        for i, (key, block) in enumerate(zip(CHECKS, blocks, strict=True)):
            start, finish = physical[i//2]
            request, text = block.split("\n", 1)
            require(request == f"{start} {finish} {key[2]}", f"wrong request: {request}")
            if text != "MISSING\n":
                points[key] = observation(text, start, finish, key[2], tag, mode, len(bindings)>1)
    return result


def measure(folder, mapping, report, views, mode, label, bindings, *, omit=False):
    """A single corner reference or a full native multi-corner session."""
    require(digest(folder / "mapped.v") == mapping["netlist"], "stale mapped hardware")
    for name in bindings.values():
        require(digest(views[name]) == report["liberty"][name], f"stale library {name}")
    queries = [*bindings] + (["worst"] if len(bindings) > 1 else [])
    edges = " ".join(f"{{{a}}} {{{b}}}" for a, b in endpoints(mapping["aliases"]))
    libraries = " ".join(f"{k} ../{views[v].name}" for k, v in bindings.items())
    source = folder.parent / f"{mode}.sdc"
    contract = report["modes"][mode]
    require(digest(source) == contract["sdc"], "stale SDC")
    text = source.read_text()
    if omit:
        line = "set_output_delay -clock clk -min -0.2 [get_ports {sum[4]}]\n"
        require(text.count(line) == 1, "no unique output budget")
        text = text.replace(line, "")
    sdc = folder / f"{label}.sdc"
    sdc.write_text(text)
    config = report["driver"]
    body = (f"set sdc {sdc.name}\nset bindings {{{libraries}}}\nset queries {{{' '.join(queries)}}}\n"
            f"set transition {config['input_transition_ns']}\nset load {config['output_load_pf']}\n"
            f"set pairs {{{edges}}}\n"+PROBE.read_text())
    token = identity([mode, mapping, contract, report["liberty"], bindings, digest(sdc), body])
    script = folder / f"{label}.tcl"
    script.write_text(f"set identity {token}\nputs \"BEGIN $identity\"\n"+body)
    started = perf_counter_ns()
    data = run(folder, "sta", "-no_init", "-no_splash", "-exit", script.name, timeout=60)
    elapsed = perf_counter_ns()-started
    log = folder / f"{label}.log"
    log.write_text(data)
    evidence = dict(token=token, sdc=digest(sdc), tcl=digest(script), log=digest(log),
                    bindings=bindings, mode=mode, queries=queries)
    tables = parse(data, token, mapping["aliases"], mode, bindings, queries)
    return tables, evidence, elapsed
