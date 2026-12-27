"""Query and read back one independent OpenSTA observation per required check."""
from decimal import Decimal
from pathlib import Path
import re

from ..project_manifest.__main__ import digest as identity
from ..stage7d.measure import digest
from ..syntax.verify_rtl import run
from . import CHECKS, PAIRS, WIDTHS
from .constraints import ns

TCL = Path(__file__).with_name("check.tcl")
FAULTS = {"missing": ("total[4]", "sum[4]"), "cut": ("left[0]", "total[4]")}


def scenario(text, aliases, name):
    if name == "missing":
        return "".join(s for s in text.splitlines(keepends=True) if "{sum[4]}" not in s)
    if name == "cut":
        start, end = FAULTS["cut"]
        return (text + f"set_false_path -from [get_cells {aliases[start]['cell']}] "
                f"-to [get_pins {aliases[end]['capture']}]\n")
    if name not in ("base", "tight"):
        raise ValueError(name)
    return text


def endpoints(aliases):
    return [(aliases[a]["launch"] if a in aliases else a,
             aliases[b]["capture"] if b in aliases else b) for a, b in PAIRS]


def validate_path(text, start, end, mode):
    if not text.startswith(f"OBSERVED {start} {end}\n"):
        raise ValueError(f"different endpoints for {start} {end}")
    if f"Path Group: clk\nPath Type: {mode}\n" not in text or text.count("clock clk (rise edge)") != 2:
        raise ValueError(f"different edge or path type for {start} {end}")
    # The input delay is added to arrival. The output delay is subtracted
    # from required time. Check the effective values on every individual bit.
    for direction, expected in (("input", {"min": "0.1", "max": "0.2"}),
                                ("output", {"min": "0.05", "max": "-0.15"})):
        entries = re.findall(rf"^\s*(-?[\d.]+)\s+-?[\d.]+(?:\s+[v^])?\s+{direction} external delay", text, re.M)
        required = "/" not in (start if direction == "input" else end)
        if list(map(Decimal, entries)) != ([Decimal(expected[mode])] if required else []):
            raise ValueError(f"unexpected {direction} delay at {start} {end}")
    values = re.findall(r"(-?\d+\.\d+)\s+slack \((\w+)\)", text)
    if len(values) != 1:
        raise ValueError("missing or duplicate slack")
    value, flag = values[0]
    if flag != ("VIOLATED" if Decimal(value) < 0 else "MET"):
        raise ValueError(f"inconsistent slack {value} {flag}")
    return value


def readback(log, token, aliases, period):
    if "Error:" in log or not log.startswith(f"INPUT {token}\n") or not log.endswith(f"END {len(CHECKS)}\n"):
        raise ValueError(f"stale, incomplete or failed STA report: {log[:300]}")
    header, *blocks = log.split("CHECK ")
    clocks = re.findall(r"^CLOCK (\S+) ([\d.]+)$", header, re.M)
    waves = re.findall(r"^clk\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)$", header, re.M)
    if clocks != [("clk", f"{period:.6f}")] or [list(map(Decimal, w)) for w in waves] != [
            [period, 0, Decimal(period)/2]]:
        raise ValueError("wrong clock count, period or waveform")
    cells = [row["cell"] for row in aliases.values()]
    ports = ["clk"] + [f"{name}[{i}]" for name, n in WIDTHS.items() for i in range(n)]
    for tag, expected in (("REG", cells), ("RISE", cells), ("PORT", ports)):
        actual = re.findall(rf"^{tag} (\S+)$", header, re.M)
        if sorted(actual) != sorted(expected):
            raise ValueError(f"{tag}: missing or extra objects")
    slacks, locations = {}, {}
    pairs = endpoints(aliases)
    for i, (key, block) in enumerate(zip(CHECKS, blocks, strict=True)):
        first, last = pairs[i//2]
        line, details = block.split("\n", 1)
        if line != f"{first} {last} {key[2]}":
            raise ValueError(f"misordered or wrong check {key}")
        locations[key] = log[:log.index("CHECK "+line+"\n")].count("\n") + 1
        if details.splitlines()[0] != "MISSING":
            slacks[key] = validate_path(details, first, last, key[2])
    clock = dict(name=clocks[0][0], period_ns=clocks[0][1], waveform_ns=list(waves[0][1:]),
                 rising_registers=len(cells))
    return slacks, locations, clock


def summarize(slacks, locations):
    missing = sorted(set(CHECKS) - slacks.keys())
    if slacks.keys() - set(CHECKS):
        raise ValueError("unexpected timing pair")
    groups = {}
    for mode in ("min", "max"):
        keys = [k for k in slacks if k[2] == mode]
        if not keys:
            raise ValueError(f"no checks for {mode}")
        worst = min(keys, key=lambda k: Decimal(slacks[k]))
        violations = [k for k in keys if Decimal(slacks[k]) < 0]
        groups[mode] = dict(worst=list(worst[:2]), slack_ns=slacks[worst],
                            violating_pairs=len(violations), log_line=locations[worst])
    status = ("incomplete" if missing else "violated" if any(
        s["violating_pairs"] for s in groups.values()) else "met")
    return dict(expected=len(CHECKS), observed=len(slacks), missing=missing, status=status,
                **groups)


def analyze(folder, corner, library, config, mapping, name, timing):
    aliases = mapping["aliases"]
    period = 1 if name == "tight" else 10
    source = folder.parent / ("tight.sdc" if name == "tight" else "base.sdc")
    sdc = scenario(source.read_text(), aliases, name)
    label = f"{corner}-{name}"
    (folder / f"{label}.sdc").write_text(sdc)
    if digest(folder/"mapped.v") != mapping["netlist"]:
        raise ValueError("not the original mapped implementation")
    pins = " ".join(f"{{{a}}} {{{b}}}" for a, b in endpoints(aliases))
    token = identity([corner, name, config, timing, digest(TCL), digest(library),
                      mapping, digest(folder/f"{label}.sdc")])
    program = (f"puts {{INPUT {token}}}\nset transition {ns(config['input_transition_ns'])}\n"
               f"set load {ns(config['output_load_pf'])}\nset pairs {{{pins}}}\n"
               f"set library ../{library.name}\nset sdc {label}.sdc\n" + TCL.read_text())
    (folder / f"{label}.tcl").write_text(program)
    log = run(folder, "sta", "-no_init", "-no_splash", "-exit", f"{label}.tcl")
    (folder / f"{corner}-{name}.log").write_text(log)
    if log.count("Warning:") != (2 if name == "missing" else 0):
        raise ValueError(f"unexpected warning count: {log[:500]}")
    slacks, lines, clock = readback(log, token, aliases, period)
    summary = summarize(slacks, lines)
    summary.update(inputs=token, warnings=log.count("Warning:"), clock=clock,
                   log_sha256=digest(folder / f"{label}.log"))
    return summary, slacks


def validate_scenes(observed):
    """Only the clock may move in the timing edit, only two checks in each fault."""
    base, tight = observed["base"], observed["tight"]
    if base.keys() != set(CHECKS) or tight.keys() != base.keys():
        raise ValueError("incomplete reference analysis")
    for key, value in base.items():
        if Decimal(value) <= 0:
            raise ValueError(f"reference violation at {key}")
        shift = 9 if key[2] == "max" else 0
        if abs(Decimal(value) - Decimal(tight[key]) - shift) > Decimal("0.000003"):
            raise ValueError(f"unexpected period response at {key}")
    for name, pair in FAULTS.items():
        if observed[name] != {k: v for k, v in base.items() if k[:2] != pair}:
            raise ValueError(f"wrong {name} coverage or changed slack")
    return [k for k, value in tight.items() if Decimal(value) < 0]


def check_rejection(log, token, aliases):
    """Exercise the importer on real truncated, stale and mislabelled reports."""
    first = aliases["left[0]"]["capture"]
    wrong = aliases["right[0]"]["capture"]
    block = log.split("CHECK ")[1]
    changed = {
        "old_build": log.replace(token, "0"*64, 1),
        "lost_check": log.replace("CHECK "+block, "", 1),
        "incomplete": log.split("END ")[0],
        "retarget": log.replace(f"OBSERVED lhs[0] {first}", f"OBSERVED lhs[0] {wrong}", 1),
        "edge": log.replace("clock clk (rise edge)", "clock clk (fall edge)", 1),
        "io": log.replace("0.100000", "0.110000", 1),
    }
    for name, text in changed.items():
        try:
            readback(text, token, aliases, 10)
        except ValueError:
            continue
        raise ValueError(f"accepted {name} report")
    return sorted(changed)
