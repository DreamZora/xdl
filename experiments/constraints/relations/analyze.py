"""Audit all reviewed Q to D checks rather than a global worst-path summary."""
from decimal import Decimal
import re

from ...stage7d.measure import digest
from ...syntax.verify_rtl import run
from . import CHECKS, HERE, SCENARIOS, WAIVABLE, bind, require, sdc

GROUP = "set_clock_groups -asynchronous -group [get_clocks clk_src] -group [get_clocks clk_dst]\n"
FAULTS = {
    "silent_cut": ("unknown", "E_REL_COVERAGE"),
    "group_cut": ("asynchronous", "E_REL_COVERAGE"),
    "ignored_q": ("asynchronous", "E_REL_COVERAGE"),
    "second_stage": ("asynchronous", "E_REL_COVERAGE"),
    "same_waveform": ("generated", "E_REL_GENERATED"),
    "wrong_divisor": ("generated", "E_REL_CLOCKS"),
}


def mutate(label, text, pins):
    if label in ("silent_cut", "group_cut"):
        return text + GROUP
    if label == "ignored_q":
        return text.replace("/CLK]", "/Q]")
    if label == "second_stage":
        _, a, b = pins["request"]
        return text + f"set_false_path -from [get_pins bridge/{a}/CLK] -to [get_pins bridge/{b}/D]\n"
    if label == "same_waveform":
        return text + "create_clock -name clk_dst -period 20 [get_pins divider/Q]\n"
    if label == "wrong_divisor":
        return text.replace("-divide_by 2", "-divide_by 4")
    return text


def _path(block, key, stage, kind, pins, generated):
    """Check the launch and capture clocks, phase and separation for this pair."""
    a, b = pins[key][stage-1:stage+1]
    label = f"{key}.{stage}.{kind}"
    require(block.startswith(f"OBSERVED bridge/{a}/Q bridge/{b}/D\n"), "ENDPOINT", label)
    capture = "clk_dst'" if key in ("request", "writer_up") else "clk_src"
    launch = capture if stage == 2 else ("clk_src" if capture == "clk_dst'" else "clk_dst'")
    group = capture.rstrip("'")
    require(f"Path Group: {group}\nPath Type: {kind}\n" in block, "GROUP", label)
    edges = re.findall(r"^\s*[-.0-9]+\s+([-.0-9]+)\s+clock (\S+) \(rise edge\)", block, re.M)
    require([clock for _, clock in edges] == [launch, capture], "EDGE", label)
    t0, t1 = (Decimal(text) for text, _ in edges)
    periods = {"clk_src": 10, "clk_dst'": 20 if generated else 10}
    for t, clock in ((t0, launch), (t1, capture)):
        phase = 0 if clock == "clk_src" else periods[clock]//2
        require((t-phase) % periods[clock] == 0, "PHASE", label)
    if stage == 2:
        interval = periods[capture] if kind == "max" else 0
    elif generated:
        interval = 10 if kind == "max" else 0
    else:
        interval = 5 if kind == "max" else -5
    require(t1-t0 == interval, "INTERVAL", label)
    slack = re.findall(r"^\s*([-.0-9]+)\s+slack \((MET|VIOLATED)\)", block, re.M)
    require(len(slack) == 1 and (Decimal(slack[0][0]) >= 0) == (slack[0][1] == "MET"),
            "SLACK", label)
    return dict(launch_ns=int(t0), capture_ns=int(t1), slack_ns=slack[0][0], status=slack[0][1])


def inspect(log, name, pins):
    generated = name == "generated"
    actual = re.findall(r"^CLOCK (\S+) (\S+)$", log, re.M)
    dest = 20 if generated else 10
    require(len(actual) == 2 and {key: Decimal(v) for key, v in actual}
            == {"clk_src": 10, "clk_dst": dest}, "CLOCKS", actual)
    props = re.findall(r"^(clk_src|clk_dst) +([.0-9]+) +([.0-9]+) +([.0-9]+)( \(generated\))?$",
                       log, re.M)
    expected = {"clk_src": (10, 0, 5, False), "clk_dst": (dest, 0, dest//2, generated)}
    require(len(props) == 2 and {p: (Decimal(t), Decimal(r), Decimal(f), bool(g))
                                for p, t, r, f, g in props} == expected, "GENERATED", name)
    require(log.rstrip().endswith("FINISHED"), "INCOMPLETE", name)
    blocks = log.split("QUERY ")[1:]
    require(len(blocks) == len(CHECKS), "COUNT", name)
    found, missing = {}, []
    for block, (key, stage, kind) in zip(blocks, CHECKS, strict=True):
        header, _, body = block.partition("\n")
        label = f"{key}.{stage}.{kind}"
        require(header == f"{key}.{stage} {kind}", "QUERY", header)
        if body.startswith("MISSING\n"):
            missing.append(label)
        else:
            found[label] = _path(body, key, stage, kind, pins, generated)
    waived = [f"{k}.1.{kind}" for k, s, kind in CHECKS
              if name == "asynchronous" and s == 1 and k in WAIVABLE]
    require(missing == waived, "COVERAGE", f"expected {waived}, missing {missing}")
    require(not re.search(r"^(Warning|Error):", log, re.M), "WARNING", name)
    return dict(primary=1 if generated else 2, generated=int(generated), waived=waived,
                relation=name, unresolved=name == "unknown", checks=found)


def analyze(folder, label, timing, pins):
    name, expected_error = FAULTS.get(label, (label, None))
    spec = SCENARIOS[name]
    clocks = bind(name, spec, timing[spec["board"]])
    text = mutate(label, sdc(spec, clocks, pins), pins)
    (folder/f"{label}.sdc").write_text(text)
    queries = [f"{key}.{stage} bridge/{chain[stage-1]}/Q bridge/{chain[stage]}/D"
               for key, chain in pins.items() for stage in (1, 2)]
    script = (f"set board {spec['board']}\nset file {label}.sdc\n"
              + "set pairs {" + " ".join(queries) + "}\n" + (HERE/"query.tcl").read_text())
    (folder/f"{label}.tcl").write_text(script)
    log = run(folder, "sta", "-no_init", "-no_splash", "-exit", f"{label}.tcl")
    path = folder/f"{label}.log"
    path.write_text(log)
    try:
        verdict = inspect(log, name, pins)
    except ValueError as exc:
        if not expected_error or not str(exc).startswith(expected_error+":"):
            raise
        verdict = dict(rejected=str(exc), warnings=re.findall(r"^Warning: .*", log, re.M),
                       observed=log.count("OBSERVED "), missing=log.count("MISSING"))
        if label == "ignored_q":
            require(len(verdict["warnings"]) == 2 and verdict["observed"] == 16,
                    "WARNING", verdict)
    else:
        require(not expected_error, "NEGATIVE", label)
    return verdict | dict(sdc=text, log_sha256=digest(path))
