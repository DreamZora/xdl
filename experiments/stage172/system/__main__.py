"""Replay both access policies from the command pins through an independent SV receiver."""
import argparse
from difflib import unified_diff
import json
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit
from experiments.stage92.mask.replay import FORMATS
from experiments.stage133bind.sandbox import isolate
from .external import sampler, station
from .oracle import POLICY, suite
from .receiver.check import check as receiver, export
from .vectors import HERE, audit, jsonl

LIBS = ["--library-root", "cdc", "--library-root", "stdlib"]
STATES = {"original": 84, "swapped": 100, "repaired": 100, "chain": 101}


def prepare(work, exe):
    work.mkdir()
    for name in ("sampler.xum.in", "burst.xum", "original/burst.xum", "hand/replies.xum",
                 "replies.json", "probes.json", "red.toml", "blue.toml", "short.jsonl"):
        (work / name).parent.mkdir(exist_ok=True)
        copyfile(HERE / name, work / name)
    for name in ("digest.xum", "tb.sv"):
        copyfile(HERE / "receiver" / name, work / name)
    copytree(HERE.parents[1] / "stage167/lib", work / "cdc")
    copytree(HERE.parents[2] / "stdlib/std", work / "stdlib/std")
    cmd = [*isolate(exe, work), "/xumi"]
    wire = [*cmd, "wiring"]
    plan, = json.loads(call(work, *wire, "plan", "replies.json", *LIBS))["candidates"]
    source = call(work, *wire, "emit", "replies.json", "chain", *LIBS)
    (work / "replies.xum").write_text(source)
    actual = json.loads(call(work, *wire, "check", "replies.json", "replies.xum", *LIBS))
    require(set(plan["contract"]["checks"]) == set(actual["checked"]), actual)
    steps = {s["component"]: s["state_bits"] for s in actual["chain"]["steps"]}
    require(steps == {"std.stream.group_arbiter": 3, "io.handoff.mailbox": 25}, steps)
    return cmd, dict(checked=len(actual["checked"]), state_bits=steps)


def swap(source):
    wrong = edit(source, "channel_a, commands.dst.data), reading = temp",
                         "channel_a, commands.dst.data), reading = volts")
    wrong = edit(wrong, "channel_b, commands.dst.data), reading = volts",
                        "channel_b, commands.dst.data), reading = temp")
    name = "sampler.xum.in"
    patch = unified_diff(source.splitlines(True), wrong.splitlines(True), name, name, n=0)
    require("".join(patch) == (HERE / "swapped.patch").read_text(), "stale patch")
    return wrong


def collect(work, cmd, config, variant, engine):
    original = variant == "original"
    crossed = variant == "swapped"
    burst = "original/burst.xum" if original else "burst.xum"
    replies = "replies.xum" if variant == "chain" else "hand/replies.xum"
    args = ["--lib", burst, "--lib", replies, *LIBS]
    source = (HERE / "sampler.xum.in").read_text()
    (work / "sampler.xum.in").write_text(swap(source) if crossed else source)
    expand = [*cmd, "expand", "sampler.xum.in", "--config", config + ".toml",
              "-o", "sampler.xum", *args]
    report = json.loads(call(work, *expand))
    require(report["compiled"] and json.loads(call(work, *expand, "--check"))
            == report | dict(checked=True), report)
    top = ["sampler.xum", *args]
    wiring = call(work, *cmd, "wiring", "check", "probes.json", *top, fails=crossed)
    state = json.loads(call(work, *cmd, "resources", *top))["estimate"]
    require(state["state_bits"] == STATES[variant] and state["synchronizer_bits"] == 8, state)
    rows = suite(config, original=original)
    (work / "events.jsonl").write_text(jsonl(rows))
    run = [*cmd, *top, "--engine", engine, "--events", "events.jsonl"]
    if crossed:
        require("E_WIRING" in wiring and "sampler.heat.reading" in wiring
                and "expected sampler.temp" in wiring and "got sampler.volts" in wiring, wiring)
        fault = subprocess.run(run, cwd=work, capture_output=True, text=True, timeout=60)
        require(fault.returncode == 1 and len(fault.stdout.splitlines()) == 33 and
                "E_MISMATCH: event 34 signal=payload expected=16 actual=201" in fault.stderr,
                fault.stderr)
        observations = dict(event=34, signal="payload", expected=16, actual=201,
                            endpoint="sampler.heat.reading")
    else:
        trace = list(map(json.loads, call(work, *run).splitlines()))
        require(trace.pop() == dict(engine=engine, status="ok", events=len(rows), checked=len(rows)-1),
                (engine, config, variant))
        observed = []
        for n, ((t, p, expected), row) in enumerate(zip(rows, trace, strict=True), 1):
            require(row["event"] == n and (expected is None or expected == row["after"]), row)
            observed.append((t, p, row["after"]))
        observations = audit(config, original, observed)
        if config == "red" and variant == "chain":
            require((work / "short.jsonl").read_text() == jsonl(rows[:92]), "stale short test")
            call(work, *run[:-1], "short.jsonl")
    hardware = {fmt: call(work, *cmd, *top, "--emit", fmt) for fmt in FORMATS}
    return observations, hardware


def produce(work, exe, engine):
    cmd, paths = prepare(work, exe)
    ip = {"parametric": export(work, cmd, "parametric", "--parametric")}
    results, designs = {}, {}
    for config in POLICY:
        ip[config] = export(work, cmd, config, "-P", "PARITY=" + str(config == "blue").lower())
        ledger = {}
        for variant in STATES:
            ledger[variant], designs[config, variant] = collect(work, cmd, config, variant, engine)
        require(ledger.pop("chain") == ledger["repaired"], config)
        results[config] = ledger
    return dict(chain=paths, ledger=results), designs, ip


def verify(x, jit):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        native = produce(work / "native", x, "interpreter")
        require(produce(work / "orc", jit, "orc") == native, "engine, output or package mismatch")
        report, designs, ip = native
        costs = {}
        for (config, variant), outputs in designs.items():
            path = work / f"{config}-{variant}"
            path.mkdir()
            counts = {fmt: sampler(path / fmt, rtl, fmt, config, variant)
                      for fmt, rtl in outputs.items()}
            for mode, key in (("fixed", config), ("parametric", "parametric")):
                counts[mode] = station(path / mode, config, variant, outputs["sv"],
                                       ip[key], mode == "parametric")
            require(counts["fixed"] == counts["parametric"], (config, variant, counts))
            costs[path.name] = dict(state_bits=STATES[variant], **counts)
        return report | dict(engines=["interpreter", "orc"], hardware=costs, receiver=receiver(x, jit))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.compiler, args.jit), indent=2))
