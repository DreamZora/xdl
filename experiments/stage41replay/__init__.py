"""Replay the exact SG13G2 Dispatch mapping, preserving the STA inputs."""
import re
import shutil

from xumi_tools.project import digest
from xumi_tools.timing import LIBRARIES, TYPICAL
from ..stage30c.measure import load, run
from ..stage40b import HERE, PINS, reference, require, schedule
from ..stage40b.run import check, decode
from .evidence import faults, verify

__all__ = ["replay", "verify"]


def miswire(text, fault):
    """Replace all mapped cell inputs on one primary input net, leaving the port intact."""
    pin, const = {"msb": ("req[64]", "1'b0"), "ready": ("ready_out", "1'b1")}[fault]
    pattern = rf"(?m)^(\s*\.\w+\(){re.escape(pin)}(\),?)$"
    mutant, count = re.subn(pattern, rf"\g<1>{const}\g<2>", text)
    require(count and mutant.count(pin) == (0 if fault == "msb" else 3),
            f"unexpected fanout or port layout for {pin}")
    return mutant, count


def simulate(work, name, expected, target=None, suffix=()):
    design = name+".v"
    run(work, "iverilog", "-g2001", "-tnull", "cells.v", design)
    run(work, "iverilog", "-g2012", "-s", "bench", "-o", name+".sim",
        "cells.v", design, "bench.sv")
    log = run(work, "vvp", name+".sim")
    path = work/(name+".log")
    path.write_text(log)
    observations = list(decode(log))
    first = check(observations, expected)
    require(first == target, f"{design}: first {first}, expected {target}")
    if suffix:
        require([row["after"] for row in observations[-len(suffix):]] == list(suffix),
                f"{design}: failed to observe the premature dequeue")
    return digest(path)


def replay(work, lag):
    """Return deterministic JSON-ready evidence. Only map.lib and mapped.v are required."""
    require(lag in (2, 3), "expected two or three stages")
    require(digest(work/"map.lib") == LIBRARIES[TYPICAL], "wrong SG13G2 mapping corner")
    bench = work/"replay41"
    bench.mkdir(exist_ok=True)
    for name in ("map.lib", "mapped.v"):
        shutil.copyfile(work/name, bench/name)
    shutil.copyfile(HERE/"bench.sv", bench/"bench.sv")
    rows = schedule()
    expected, stats = reference(rows, lag)
    prior = load(HERE/"results.json")["cases"][f"{lag}-normal"]
    require(len(expected) == 8792 and prior["stats"] == stats, "changed transaction coverage")
    stimulus = [" ".join(f"{pins[k]:x}" for k in PINS)+"\n" for _, pins in rows]
    (bench/"stim.txt").write_text("".join(stimulus))
    for name in ("stim.txt", "bench.sv"):
        require(digest(bench/name) == prior["files"][name], f"changed 40b {name}")
    run(bench, "yosys", "-q", "-p", "read_liberty -ignore_miss_func map.lib; write_verilog -noattr cells.v")
    files = {name: digest(bench/name) for name in ("map.lib", "mapped.v", "cells.v", "bench.sv", "stim.txt")}
    trace = simulate(bench, "mapped", expected)
    require(len(prior["hardware"]) == 4 and
            all(case["before"] == case["after"] == trace for case in prior["hardware"].values()),
            "changed 40b pin trace")
    controls = {}
    for name, fault in faults(rows, lag).items():
        mutated, count = miswire((bench/"mapped.v").read_text(), name)
        (bench/(name+".v")).write_text(mutated)
        cycles, suffix = fault["cycle"], ()
        if lag == 3 and name == "ready":
            # At the next rising edge the full queue trades its first
            # transaction for the fifth input. The second response is exposed.
            old = dict(expected[fault["event"]-1], ready_in=1)
            second = rows[cycles-3][1]
            suffix = old, dict(old, tag_out=second["tag_in"], grant=second["req"])
            cycles += 1
        (bench/"stim.txt").write_text("".join(stimulus[:cycles]))
        observed = simulate(bench, name, expected[:2*cycles], fault, suffix)
        controls[name] = dict(first=fault, events=2*cycles, changed_pins=count, netlist=digest(bench/(name+".v")),
                              trace=observed)
    (bench/"stim.txt").write_text("".join(stimulus))
    for name in ("map.lib", "mapped.v"):
        require(files[name] == digest(work/name), f"STA input changed: {name}")
    return dict(lag=lag, events=len(expected), stats=stats, files=files, trace=trace, faults=controls)
