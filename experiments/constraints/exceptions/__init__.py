"""P1 engineering adapter. No language syntax and no inferred exemptions."""
from pathlib import Path
from decimal import Decimal
import re
import subprocess
import tomllib

from ...stage10 import PAIRS
from ...syntax.verify_rtl import run

HERE = Path(__file__).parent
REVIEW = HERE / "review.toml"
MODES = HERE / "modes.sv"
TARGET = ("left[0]", "total[4]")
OTHER = ("right[0]", "total[4]")
# Independent of review.toml. These are the four pre-registered approvals.
SCOPES = {
    "uncertainty": ("stream", dict(clock="clk", setup_ps=200, hold_ps=40)),
    "budget": ("stream", dict(min_ps=200, max_ps=550)),
    "static": ("fixed_lsb", dict(check="setup")),
    "multi": ("stable_three", dict(setup_ref="end", setup_cycles=3,
                                 hold_ref="start", hold_cycles=2)),
}


def bind(aliases, pair):
    # Resolve a cell and one D pin by logical identity. Text in the review
    # can never contribute Tcl commands or wildcard selectors.
    if pair not in PAIRS or not all(name in aliases for name in pair):
        raise ValueError(f"E_SCOPE no register path for {pair}")
    a, b = (aliases[name] for name in pair)
    if (a["launch"] != a["cell"] + "/Q" or b["capture"] != b["cell"] + "/D"
            or not all(re.fullmatch(r"g[0-9]+", x["cell"]) for x in (a, b))
            or len({x["cell"] for x in aliases.values()}) != len(aliases)):
        raise ValueError(f"E_BIND untrusted or ambiguous mapping for {pair}")
    return f"-from [get_cells {{{a['cell']}}}] -to [get_pins {{{b['capture']}}}]"


def approve(name, spec, aliases, relation):
    if relation != "same_rising" or name not in SCOPES:
        raise ValueError(f"E_UNSUPPORTED {relation} {name}")
    reason = spec.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError(f"E_REASON missing reason for {name}")
    mode, fields = SCOPES[name]
    reviewed = dict(fields, mode=mode, reason=reason)
    if name != "uncertainty":
        reviewed.update(launch=TARGET[0], capture=TARGET[1])
    if spec != reviewed or any(type(spec[k]) is not type(v) for k, v in reviewed.items()):
        raise ValueError(f"E_REVIEW unapproved fields or scope for {name}")
    if name == "uncertainty":
        return [f"set_clock_uncertainty -{k} {Decimal(spec[k+'_ps'])/1000} [get_clocks clk]"
                for k in ("setup", "hold")]
    scope = bind(aliases, (spec["launch"], spec["capture"]))
    if name == "budget":
        return [f"set_{k}_delay {Decimal(spec[k+'_ps'])/1000} {scope}" for k in ("max", "min")]
    if name == "static":
        return [f"set_false_path -{spec['check']} {scope}"]
    return [f"set_multicycle_path -{k} -{spec[k+'_ref']} {spec[k+'_cycles']} {scope}"
            for k in ("setup", "hold")]


def inputs(aliases):
    raw = REVIEW.read_text()
    review = tomllib.loads(raw)
    if review.keys() != SCOPES.keys():
        raise ValueError("E_REVIEW expected all and only registered scenarios")
    lines = raw.splitlines()
    return {name: dict(**spec, source=REVIEW.name, line=1+lines.index(f"[{name}]"),
                       commands=approve(name, spec, aliases, "same_rising"))
            for name, spec in review.items()}


def modes(work):
    run(work, "iverilog", "-g2012", "-s", "modes", "-o", "modes", "cells.v", "mapped.v",
        str(MODES.resolve()))
    if run(work, "vvp", "modes").splitlines() != ["STATIC 128", "MULTI 256"]:
        raise ValueError("incomplete operating mode evidence")
    failures = dict(moving="MOVED_STATIC i=2", unstable="UNSTABLE i=7 slot=1")
    for fault, reason in failures.items():
        p = subprocess.run(["vvp", "modes", "+" + fault], cwd=work, text=True, timeout=30,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if p.returncode != 1 or reason not in p.stdout or "MULTI 256" in p.stdout:
            raise ValueError(f"missing {reason} rejection: {p.stdout}")
    return dict(fixed_lsb=128, stable_three=256, rejected=failures)
