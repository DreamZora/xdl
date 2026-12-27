"""Independent path effect checks. No SDC selector enumerates required paths."""
from dataclasses import dataclass
from decimal import Decimal as D
import re

from ...stage10 import CHECKS, WIDTHS
from ...stage10.analyze import endpoints, validate_path
from . import TARGET, OTHER
from .engine import FAULTS

TOLERANCE = D("0.000004")  # ns, four femtoseconds at the report boundary
NUMBER = r"(-?[0-9]+\.[0-9]+)"
LO, HI = (*TARGET, "min"), (*TARGET, "max")
ALL = set(CHECKS)
CUTS = {
    "static": {HI},
    "masked_budget": {HI},
    "wrong_launch": {(*OTHER, "max")},
    "wrong_capture": {("left[0]", "total[3]", "max")},
    "cut_both": {LO, HI},
    "cut_group": {k for k in CHECKS if k[1:] == ("total[4]", "max")},
}


def close(x, y):
    return abs(x-y) <= TOLERANCE


@dataclass(frozen=True)
class Check:
    edges: tuple
    margin: D
    budget: D | None
    arrival: D
    required: D
    library: D | None
    slack: D


def decode(block, start, end, mode):
    if not block.startswith(f"OBSERVED {start} {end}\n") or (
            f"Path Group: clk\nPath Type: {mode}\n" not in block):
        raise ValueError("E_REPORT wrong start, capture or check type")

    def values(label):
        return [D(n) for n in re.findall(r"^\s*" + NUMBER + r"\s+" + label + "$", block, re.M)]

    arrival, negative = values("data arrival time")
    required, copied = values("data required time")
    if required != copied or arrival != -negative:
        raise ValueError("E_REPORT inconsistent required or arrival time")
    margins = re.findall(r"^\s*" + NUMBER + r"\s+" + NUMBER + r"\s+clock uncertainty$", block, re.M)
    margin = D(0)
    if margins:
        (change, subtotal), = margins
        margin = D(change)
        if not margin:
            raise ValueError("E_REPORT zero uncertainty in explicit margin")
    libraries = re.findall(r"^\s*" + NUMBER + r"\s+" + NUMBER + r"\s+library (\w+) time$", block, re.M)
    if "/" in end:
        (correction, total, kind), = libraries
        if kind != ("setup" if mode == "max" else "hold") or D(total) != required:
            raise ValueError("E_REPORT wrong library check")
        library = D(correction)
    else:
        if libraries:
            raise ValueError("E_REPORT library check on port")
        library = None
    bounds = re.findall(r"^\s*" + NUMBER + r"\s+" + NUMBER + r"\s+(max|min)_delay$", block, re.M)
    edges = tuple(D(t) for t in re.findall(NUMBER + r"\s+clock clk \(rise edge\)", block))
    if bounds:
        (first, second, direction), = bounds
        if (edges or first != second or direction != mode or library is None or "/" not in start
                or "clock clk (" in block or "external delay" in block):
            raise ValueError("E_REPORT bad explicit path delay")
        budget = D(first)
        if not close(required, budget + library):
            raise ValueError("E_REPORT budget and library check disagree")
    else:
        # This also checks the independent Stage 10 I/O signs for each bit.
        validate_path(block, start, end, mode)
        budget = None
        if len(edges) != 2 or edges[0] != 0:
            raise ValueError("E_REPORT missing launch or capture edge")
        if margins and not close(D(subtotal), edges[1]+margin):
            raise ValueError("E_REPORT inconsistent uncertainty subtotal")
        if library is not None and not close(required, edges[1]+margin+library):
            raise ValueError("E_REPORT capture edge or uncertainty disagrees with required time")
    (value, mark), = re.findall(NUMBER + r"\s+slack \((\w+)\)", block)
    slack = D(value)
    target = required-arrival if mode == "max" else arrival-required
    if not close(slack, target) or mark != ("MET" if slack >= 0 else "VIOLATED"):
        raise ValueError("E_REPORT inconsistent slack")
    return Check(edges, margin, budget, arrival, required, library, slack)


def readback(log, token, aliases):
    if ("Error:" in log or "Warning:" in log or not log.startswith(f"INPUT {token}\n")
            or not log.endswith(f"END {len(CHECKS)}\n")):
        raise ValueError("E_STALE incomplete, failed or stale STA log")
    header, *blocks = log.split("CHECK ")
    cells = sorted(m["cell"] for m in aliases.values())
    ports = sorted(["clk"] + [f"{k}[{i}]" for k, n in WIDTHS.items() for i in range(n)])
    for label, names in [("REG", cells), ("RISE", cells), ("PORT", ports)]:
        if sorted(re.findall("^" + label + r" (\S+)$", header, re.M)) != names:
            raise ValueError("E_REPORT missing or extra " + label)
    if (re.findall(r"^CLOCK (.*)$", header, re.M) != ["clk 10.000000"] or
            re.findall(r"^clk\s+([.\d]+)\s+([.\d]+)\s+([.\d]+)$", header, re.M)
            != [("10.00", "0.00", "5.00")]):
        raise ValueError("E_REPORT wrong clock or waveform")
    result = {}
    physical = endpoints(aliases)
    for i, (key, block) in enumerate(zip(CHECKS, blocks, strict=True)):
        start, end = physical[i//2]
        line, rest = block.split("\n", 1)
        if line != f"{start} {end} {key[2]}":
            raise ValueError(f"E_REPORT incorrect pair {line}")
        if rest.splitlines()[0] == "MISSING":
            if rest.strip() not in ("MISSING", f"MISSING\nEND {len(CHECKS)}"):
                raise ValueError("E_REPORT unexpected data after missing path")
        else:
            result[key] = decode(rest, start, end, key[2])
    return result


def expected_readback(label, aliases):
    """Independent canonical write_sdc form in the pinned OpenSTA version."""
    a = aliases[TARGET[0]]["cell"]
    b = aliases[TARGET[1]]["cell"]
    path = f"-from [get_cells {{{a}}}] -to [get_pins {{{b}/D}}]"
    return {
        "base": [],
        "uncertainty": ["set_clock_uncertainty -hold 0.0400 clk",
                        "set_clock_uncertainty -setup 0.2000 clk"],
        "budget": [f"set_max_delay {path} 0.5500", f"set_min_delay {path} 0.2000"],
        "static": [f"set_false_path -setup {path}"],
        # OpenSTA omits the default -start for hold and -end for setup.
        "multi": [f"set_multicycle_path -hold {path} 2",
                  f"set_multicycle_path -setup {path} 3"],
    }[label]


def expected_effect(label, key):
    """Independent analytical prediction, including each injected failure."""
    setup = key[2] == "max"
    default = D(10 if setup else 0)
    capture = default
    margin = D(0)
    bound = None
    if label == "uncertainty" or label == "missing_margin" and setup:
        margin = D("-0.20" if setup else "0.04")
    elif label == "swapped":
        margin = D("-0.04" if setup else "0.20")
    if key[:2] == TARGET:
        if label in ("budget", "masked_budget") or label == "missing_min" and setup:
            bound = D("0.55" if setup else "0.20")
        if label in ("multi", "no_hold", "wrong_hold", "flip_ref"):
            capture = D(30 if setup else {"no_hold": 20, "wrong_hold": 10}.get(label, 0))
    edges = (D(0), capture) if bound is None else ()
    delta = (capture if bound is None else bound) + margin - default
    return edges, margin, bound, delta


def mismatch(label, key, value, baseline):
    edges, margin, bound, delta = expected_effect(label, key)
    return ((value.edges, value.margin, value.budget) != (edges, margin, bound)
            or not close(value.arrival, baseline.arrival)
            or not close(value.required, baseline.required + delta)
            or not close(value.slack, baseline.slack + (delta if key[2] == "max" else -delta)))


def compare(label, actual, base, written, aliases):
    """Check the observed fault itself before asking whether policy would detect it."""
    if set(base) != ALL or min(x.slack for x in base.values()) <= 0:
        raise ValueError("E_BASE missing or violating baseline")
    if set(actual) != ALL - CUTS.get(label, set()):
        raise ValueError(f"E_COVER unexpected scope for {label}: {sorted(ALL - actual.keys())}")
    bad = [key for key, value in actual.items() if mismatch(label, key, value, base[key])]
    if bad:
        raise ValueError(f"E_EFFECT {label} {bad[0]}: {actual[bad[0]]}, base {base[bad[0]]}")
    approved = FAULTS.get(label, label)
    expected = ALL - CUTS.get(approved, set())
    wrong = sorted(k for k in expected & actual.keys() if mismatch(approved, k, actual[k], base[k]))
    missing, extra = sorted(expected - actual.keys()), sorted(actual.keys() - expected)
    different = written != expected_readback(approved, aliases)
    if label == "flip_ref":
        hold, setup = expected_readback("multi", aliases)
        if written != [hold.replace("-hold ", "-hold -end "), setup.replace("-setup ", "-setup -start ")]:
            raise ValueError("E_SDC flipped references absent from the tool readback")
    if different != (label in FAULTS):
        raise ValueError(f"E_SDC unexpected write_sdc result: {label} {written}")
    if (bool(wrong or missing or extra)) != (label in FAULTS and label != "flip_ref"):
        raise ValueError(f"E_EFFECT unexpected ability to distinguish {label}")
    negative = sorted(k for k, v in actual.items() if v.slack < 0)
    if label == "masked_budget" and negative:
        raise ValueError("E_EFFECT expected an apparently clean but incomplete report")
    return dict(observed=len(actual), missing=missing, extra=extra, wrong_effect=len(wrong),
                first_effect=wrong[0] if wrong else None, changed_sdc=different,
                violations=negative)
