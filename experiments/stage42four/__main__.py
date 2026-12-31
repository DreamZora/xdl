"""Replay isolated four-state probes through each distinct Yosys synthesis snapshot."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import which

from ..stage7d.measure import version
from ..stage33b.__main__ import digest, run
from ..stage36c import require
from . import BUILDS, CASES, HERE, differences, original_inputs, source, vectors
from .snapshot import compile_views, controls, simulate, synth, write_json


def fingerprint(obj):
    return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def summarize(observations, events, raw, ff, build, patterns, *, forwarded_z_depth=None):
    require(observations[0] == raw, "raw output disagrees with the oracle")
    for observed in observations:
        require(all(observed[k] == raw[k] for k in ("startup", "hold", "reset")),
                "known-control mismatch")
        want = ff if build == "default" else raw
        require(all(observed[k] in (raw[k], want[k]) for k in ("re-x", "re-z")),
                "unexpected read feedback")
    transitions = []
    previous = raw
    for i, event in enumerate(events):
        observed = observations[event["snapshot"]]
        if observed != previous:
            prior = events[i-1]
            difference = {k: differences(raw[k], observed[k]) for k in raw if raw[k] != observed[k]}
            if difference not in patterns:
                patterns.append(difference)
            transitions.append(dict(index=i, entry=prior["before"], step=prior["step"],
                                    exit=event["before"], state=patterns.index(difference)))
            previous = observed
    if build == "default":
        feedback = 0
        if forwarded_z_depth is not None:
            # A direct whole-word bypass lets OPT_EXPR pass a high-impedance
            # input through the write mux. Only the six held samples may differ.
            require(len(transitions) >= 2 and transitions[0]["step"] == "OPT_EXPR",
                    "missing whole-word data-Z transition")
            changed = patterns[transitions[0]["state"]]
            cycle = forwarded_z_depth + 3
            expected = [[cycle + (i+1)//2, "before" if i % 2 else "after", "x0x1", "z0z1"]
                        for i in range(6)]
            require(changed == {"data-z": expected}, "unexpected data-Z transition")
            prior = observations[events[transitions[0]["index"]]["snapshot"]]
            ff = {**ff, "data-z": prior["data-z"]}
            feedback = 1
        require(len(transitions) > feedback and transitions[feedback]["step"] == "OPT_DFF" and
                observations[events[transitions[feedback]["index"]]["snapshot"]] == ff,
                "unable to reproduce the feedback counterexample")
    return transitions


def replay(work, compiler, build, args, simlib, old, patterns):
    work.mkdir()
    mode, writes, depth = args
    (work/"Ram.xum").write_text(source(mode, writes))
    run(work, compiler, "Ram.xum", "-P", "W=4", "-P", f"D={depth}", "--emit", "rtlil", "-o", "ram.il")
    require(digest(work/"Ram.xum") == old["Ram.xum"] and digest(work/"ram.il") == old[BUILDS[build]],
            "source or input netlist changed since 39a")
    return observe(work, build, args, simlib, patterns)


def observe(work, build, args, simlib, patterns, *, forwarded_z=False):
    """Replay an already emitted RTLIL file against independent pin-level oracles."""
    mode, writes, depth = args
    views, events, report = synth(work)
    report["input"] = digest(work/"ram.il")
    variants = controls(work, events)
    report["bench"] = compile_views(work, views+variants, mode == "falling", simlib)
    rows, raw, ff = vectors(*args)
    trace = simulate(work, rows, len(views)+len(variants))
    observations, opened, cleared = trace[:len(views)], trace[-2], trace[-1]
    report["controls"] = {}
    for variant, actual in zip(variants, trace[len(views):-2], strict=True):
        before = observations[variant["entry"]]
        after = observations[variant["leave"]]
        label = "same" if actual == before == after else "entry" if actual == before else "exit"
        require(actual in (before, after), variant)
        report["controls"].setdefault(variant["step"], {})[variant["tag"]] = label
    report["variants"] = fingerprint(variants)
    report["faults"] = {
        "hold": differences(raw["hold"], opened["hold"])[0],
        "startup": differences(raw["startup"], cleared["startup"])[0],
    }
    require(report["faults"] == {"hold": [depth+3, "after", "1111", "0101"],
                                 "startup": [1, "before", "xxxx", "0000"]}, "missed fault")
    report["transitions"] = summarize(observations, events, raw, ff, build, patterns,
                                      forwarded_z_depth=depth if forwarded_z else None)
    report["observations"] = fingerprint([observations[e["snapshot"]] for e in events])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--candidate", type=Path, default=Path("target/word/release/xumi"))
    parser.add_argument("--out", type=Path, required=True, help="new directory")
    parser.add_argument("--compare", action="store_true")
    opts = parser.parse_args()
    out = opts.out.resolve()
    out.mkdir(parents=True)
    compilers = dict(default=opts.baseline.resolve(strict=True), word=opts.candidate.resolve(strict=True))
    tools = {name: Path(which(name)) for name in ("yosys", "yosys-abc", "vvp", "iverilog")}
    for name in ("techmap.v", "simlib.v"):
        tools[name] = tools["yosys"].parent.parent/"share/yosys"/name
    hashes = {k: digest(v) for k, v in (compilers | tools).items()}
    require(hashes["default"] != hashes["word"], "identical compiler programs")
    cases, patterns = {}, [{}]
    historic = original_inputs()
    for args in CASES:
        mode, writes, depth = args
        name = f"{mode}-{writes}-4x{depth}"
        old = historic["cases"][name]["sha256"]
        rows, raw, _ = vectors(*args)
        cycles = sum(len(txt.splitlines()) for txt in rows.values())
        cases[name] = case = dict(source=old["Ram.xum"], cycles=cycles, vectors=fingerprint(rows),
                                  oracle=fingerprint(raw))
        for build, compiler in compilers.items():
            result = replay(out/(name+"-"+build), compiler, build, args, tools["simlib.v"], old, patterns)
            case[build] = result
            print(name, build, result["snapshots"], cycles,
                  [(t["entry"], t["step"], t["state"]) for t in result["transitions"]], flush=True)
    require(hashes == {k: digest(v) for k, v in (compilers | tools).items()}, "input changed")
    report = dict(cases=cases, patterns=patterns, tools={k: hashes[k] for k in tools},
                  versions={k: version(k, "-V") for k in ("yosys", "iverilog", "vvp")},
                  compilers={k: hashes[k] for k in compilers})
    write_json(out/"results.json", report)
    if opts.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        print("different compiler builds", prior.pop("compilers") != report.pop("compilers"))
        require(prior == report, "unexpected synthesis, fixture or replay difference")


if __name__ == "__main__":
    main()
