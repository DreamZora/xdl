"""Require complete runs of the existing independent circuit oracles."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory

from ..stage7d.measure import digest
from ..stage8c.simulation import FAULTS, RELAY, TWINS, project
from ..stage8c.hardware import FILES, sources
from . import FORMATS, HERE, ROOT, fingerprint, require


def reference(stage):
    return json.loads((HERE.parent/stage/"results.json").read_bytes())


def replay(module, exe, out, *args, log_only=False):
    log = out/(module+".log")
    record = out/(module+".json")
    cmd = [sys.executable, "-m", "experiments."+module, "--compiler", exe, *args]
    if not log_only:
        cmd.extend(("--json", record))
    with log.open("wb") as stream:
        status = run(cmd, cwd=ROOT, stdout=stream, stderr=stream, timeout=1200)
    require(status.returncode == 0, f"{module}: see {log}")
    return log.read_text() if log_only else json.loads(record.read_bytes())


def names(exe, out):
    # This suite otherwise permits skipping hardware if an executable is absent.
    with (out/"names.log").open("wb") as stream:
        status = run([sys.executable, "-m", "unittest", "-v", "experiments.syntax.test_bench_names"],
                     cwd=ROOT, stdout=stream, stderr=stream, timeout=420,
                     env=dict(os.environ, XDL_COMPILER=str(exe)))
    log = (out/"names.log").read_text()
    require(status.returncode == 0 and "skipped" not in log and "test_original_fft_ports" in log
            and "Ran 5 tests" in log and log.strip().endswith("OK"), "incomplete F21 replay")
    return dict(tests=5, fft_samples=1610, fft_faults=5)


def language(exe, out):
    legacy = json.loads(replay("stage52compat", exe, out, "--compare", log_only=True))
    require(legacy["compiler"] == digest(exe) and legacy["result"] == reference("stage52compat")["result"],
            "historical compatibility")
    mapping = replay("rtl_map", exe, out)
    require(mapping.pop("compiler_sha256") == digest(exe) and
            [item["comments"] for item in mapping["core"]] == [True, False], "source map")
    ranges = replay("range_checks", exe, out)
    require(ranges["compiler_sha256"] == digest(exe) and
            ranges["designs"] == reference("range_checks")["designs"], "range checks")
    counts = Counter(case["status"] for item in ranges["designs"].values() for case in item["reports"].values())
    widths = replay("stage7d.widths", exe, out, log_only=True)
    require("22 configurations, 1002 samples" in widths and
            f"sample 14 on all four paths, compiler sha256 {digest(exe)}" in widths, "width replay")
    return dict(compat=legacy["result"], names=names(exe, out),
                source_map=dict(edits=len(mapping["edits"]), core=[row["locations"] for row in mapping["core"]],
                                digest=fingerprint(mapping)),
                ranges=dict(counts=dict(counts), designs=len(ranges["designs"]),
                            digest=fingerprint(ranges["designs"])),
                widths=dict(configurations=22, samples=1002, first=14))


def public(exe, orc, out, jobs):
    data = replay("stage52public", exe, out, "--orc", orc, "--jobs", str(jobs), "--compare")
    require(data.pop("programs") == dict(compiler=digest(exe), orc=digest(orc)), "public programs")
    rows = data["rows"]
    for name, row in rows.items():
        expect = "detected" if row["mutation"] else "passed"
        require(set(row["hardware"]) == set(FORMATS) and
                set(row["engines"]) == {"interpreter", "orc"} and
                all(r["status"] == expect for r in row["engines"].values()), name)
    return dict(public=dict(cases=len(rows), faults=sum(bool(r["mutation"]) for r in rows.values()),
                            samples=sum(r["samples"] for r in rows.values() if not r["mutation"]),
                            rejected=data["rejected"], digest=fingerprint(data)))


def memory(exe, orc, out, jobs):
    sim = replay("stage8b.simulation", exe, out, "--orc", orc)
    hardware = replay("stage8b.hardware", exe, out, "--jobs", str(jobs))
    require(sim.pop("binaries") == dict(compiler=digest(exe), orc=digest(orc)) and
            hardware.pop("compiler") == digest(exe) and sim.pop("version") == hardware["tools"].pop(0),
            "8b program drift")
    old = reference("stage8b/simulation")
    require(sim == {k: v for k, v in old.items() if k not in ("binaries", "version")},
            "8b interpreter or explicit ORC rejection changed")
    require(hardware["quick"] is False and hardware["targets"] == list(FORMATS), "8b quick")
    for name, row in hardware["designs"].items():
        require(set(row["hardware"]) == set(FORMATS) and row["config"] in sim["configs"], name)
    return dict(memory=dict(configurations=len(sim["configs"]), faults=hardware["faults"],
                            falling=sum(row["falling"] for row in sim["configs"].values()),
                            samples=hardware["samples"], digest=fingerprint([sim, hardware])))


def check_reset_map(work, exe, name, current, expected):
    """Verify each reset port and reconstruct the pre-e4f01ce7 duplicate entries."""
    if name in FAULTS:
        design, file, before, after, _ = FAULTS[name]
        cmd = project(work, exe, design, file, (before, after))
    else:
        design = {"Relay": RELAY, "Twins": TWINS}[name]
        cmd = project(work, exe, design)
    fresh = sources(work, cmd, design)
    require(fresh["netmap_sha256"] == current, f"{name}: regenerated another netmap")
    mapping = json.loads((work/"map.json").read_bytes())
    pins = [("Producer", "xdl$tx$reset"), ("Consumer", "xdl$rx$reset")]
    if design == RELAY:
        pins.extend([("AsyncFifo$W$8$D$4", "xdl$src$reset"), ("AsyncFifo$W$8$D$4", "xdl$dst$reset")])
    for unit, signal in pins:
        module = mapping["definitions"][unit]
        port = module["signals"][signal]
        require(port["generated"] == "synchronized_reset" and port["role"] == "input", name)
        for fmt in ("rtlil", "gates"):
            wires = module["netlists"][fmt]["wires"]
            line = port[fmt]["line"]
            text = (work/FILES[fmt]).read_text().splitlines()[line-1]
            require(signal not in wires and " input " in text and text.endswith("\\"+signal),
                    (name, fmt, text))
            wires[signal] = dict(line=line, **{k: port[k] for k in ("source", "msb", "lsb")})
    old = (json.dumps(mapping, sort_keys=True, indent=2)+"\n").encode()
    require(sha256(old).hexdigest() == expected, (name, "difference beyond duplicate reset wires"))


def multiclock(exe, out, jobs):
    data = replay("stage8c", exe, out, "--jobs", str(jobs))
    prior = reference("stage8c")
    require(data["tools"].pop("compiler_sha256") == digest(exe), "multiclock program")
    prior["tools"].pop("compiler_sha256")
    old = prior["invalid"]["reserved"]
    prior["invalid"]["reserved"] = old.replace("got send at", "got send (reserved word). Try 'send_data' at")
    changes = {}
    for group, names in (("cases", ("Twins", "Relay")), ("faults", ("frozen_parent", "delayed_sum"))):
        for name in names:
            hardware = prior[group][name]["hardware"]
            new = data[group][name]["hardware"]["netmap_sha256"]
            with TemporaryDirectory(dir=out) as tmp:
                check_reset_map(Path(tmp), exe, name, new, hardware["netmap_sha256"])
            changes[name] = hardware["netmap_sha256"] = new
    require(data == prior, "8c changed outside the checked map and diagnostic corrections")
    return dict(multiclock=dict(cases=len(data["cases"]), totals=data["totals"], rejected=len(data["invalid"]),
                               first={k: v["expected_first"] for k, v in data["faults"].items()},
                               netmap=changes, digest=fingerprint(data)))
