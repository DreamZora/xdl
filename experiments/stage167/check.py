"""Replay both clocks from independent edge schedules in isolated Xumi and external RTL."""

import argparse
import json
from pathlib import Path
import re
from shutil import copyfile, copytree
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from experiments.stage78lang.replay import call, require, word
from experiments.stage92.mask.clients import edit
from experiments.stage132.score.hardware import hardware as replay
from experiments.stage141events.__main__ import encode as jsonl, sandbox
from experiments.stage151.fabric.__main__ import HERE as PAIR, INGRESS, PANEL
from experiments.stage166.check import HERE as LOCAL, LIBS
from .oracle import INPUTS, OUTPUTS, suite, audit

HERE = Path(__file__).resolve().parent
CLOCKS = [(2, 5), (5, 2)]


def encode(rows):
    return jsonl(dict(inputs=p, expect=want) if want is not None else dict(inputs=p)
                 for _, p, want in rows)


def prepare(work, compiler):
    for root, target in ((PAIR/"lib", "windows"), (INGRESS, "ingress"), (HERE/"lib", "lib")):
        copytree(root, work/target)
    for source in (PANEL, LOCAL/"fabric.xum.in", LOCAL/"windows.h.in",
                   HERE/"remote.xum", HERE/"cross.toml"):
        copyfile(source, work/source.name)
    same = (LOCAL/"three.toml").read_text()
    require((work/"cross.toml").read_text()
            == edit(same, "DOMAIN = [0, 0, 0]", "DOMAIN = [0, 0, 1]"), "unexpected config change")
    out = work/"out"
    out.mkdir()
    box = sandbox(compiler, work)
    publish = [*box[:-1], "--bind", str(out), "/out", "/xumi"]
    call(work, *publish, "regmap", "panel.toml", "--out", "/out/banks")
    args = ["out/fabric.xum", *LIBS, "--lib", "remote.xum", "--library-root", "lib"]
    for name in ("fabric.xum", "windows.h"):
        cmd = [*publish, "expand", name + ".in", "--config", "cross.toml", "-o", "/out/" + name]
        if name == "fabric.xum":
            cmd.extend(args[1:])
        report = json.loads(call(work, *cmd))
        require(json.loads(call(work, *cmd, "--check")) == report | dict(checked=True), name)
    header = (out/"windows.h").read_text().splitlines()
    require(all(f"#define WINDOW_{i}_DOMAIN {d}u" in header for i, d in enumerate([0, 0, 1])), header)
    return box, args


def simulate(work, cmd, engine, host, device, rows):
    (work/"events.jsonl").write_bytes(encode(rows))
    records = list(map(json.loads, call(work, *cmd, "--engine", engine,
                                        "--events", "events.jsonl").splitlines()))
    summary = records.pop()
    require(summary == dict(engine=engine, status="ok", events=len(rows), checked=len(rows)-1),
            summary)
    observations = []
    for n, (record, (t, levels, expected)) in enumerate(zip(records, rows, strict=True), 1):
        require(record["event"] == n and set(record["after"]) == set(OUTPUTS), n)
        if expected is not None:
            require(record["after"] == expected, (n, t, record))
        observations.append((t, levels, record["after"]))
    return audit(observations, host, device)


def hardware(work, cmd, rows):
    cases = [(levels, {} if expected is None else
              {k: word(expected[k], w) for k, w in OUTPUTS.items()}) for _, levels, expected in rows]
    case = SimpleNamespace(name="third window", top="fabric", inputs=INPUTS, outputs=OUTPUTS, rows=cases)
    costs = replay(work, cmd, case, None, {})
    for fmt, cost in costs.items():
        for key, limit in (("flops", 936), ("combinational", 2600), ("depth", 32)):
            require(cost[key] <= limit, (fmt, key, cost[key], limit))
    return costs


def faults(work, cmd, engine, rows):
    """Find the first divergence, then inspect the actual bad transfers beyond it."""
    source = work/"remote.xum"
    good = source.read_text()
    source.write_text(edit(good, "wr = packet.wr,", "wr = wr,"))
    message = call(work, *cmd, "--emit", "sv", fails=True)
    require("E_CDC" in message and "target.wr" in message, message)
    report = {"bypass": "E_CDC target.wr"}
    run = [*cmd, "--engine", engine, "--events", "fault.jsonl"]
    vectors = work/"fault.jsonl"
    for name, design, signal, cutoff in (
            ("repeat", edit(good, "let submit = req & !posted", "let submit = req"),
             "s2_dispatched", 170),
            ("stale", edit(good, "dst.ready = posted", "dst.ready = 0"), "s2_returning", 260),
            ("short_reset", good, "s2_req", 600)):
        # The last case violates the board contract: deassert on the very
        # first target clock after the stop, so that it sees no reset.
        test = [(t, p | dict(rst=0, s2_rst=0) if name == "short_reset" and t == 560 else p, v)
                for t, p, v in rows if t < cutoff]
        source.write_text(design)
        vectors.write_bytes(encode(test))
        proc = subprocess.run(run, cwd=work, capture_output=True, text=True, timeout=60)
        mismatch = re.search(r"E_MISMATCH: event (\d+) signal=(\w+) expected=0 actual=1", proc.stderr)
        require(proc.returncode == 1 and mismatch and mismatch[2] == signal
                and len(proc.stdout.splitlines()) == int(mismatch[1])-1, (name, proc.stderr[:600]))
        vectors.write_bytes(jsonl(dict(inputs=p) for _, p, _ in test))
        actual = list(map(json.loads, call(work, *run).splitlines()))
        require(actual.pop() == dict(engine=engine, status="ok", events=len(test), checked=0), name)
        writes, reads = [], []
        for i in range(1, len(test), 2):
            t, p, _ = test[i]
            b = actual[i-1]["after"]
            if not p["s2_rst"] and p["s2_clk"] and b["s2_ack"] and b["s2_wr"]:
                writes.append((t, b["s2_wdata"]))
            if not p["rst"] and p["clk"] and b["m1_rvalid"] and p["m1_rready"]:
                reads.append((t, b["m1_rdata"]))
        result = dict(event=int(mismatch[1]), signal=signal)
        if name == "stale":
            require([value for t, value in reads] == [50, 0], reads)
            result.update(delivered=reads[1][0], expected=0xA5, actual=reads[1][1])
        else:
            expected = 0xFEDCBA5E if name == "repeat" else 0x712
            require(len(writes) == 2 and writes[0] == (100, 0xFEDCBA5E)
                    and writes[1][1] == expected, writes)
            result.update(extra_write=writes[1][0], data=expected)
        report[name] = result
    require(source.read_text() == good, "restore remote module")
    return report


def exercise(compiler, engine, synth):
    from .timing import check_timing

    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        box, args = prepare(work, compiler.resolve(strict=True))
        cmd = [*box, *args]
        report = dict(timing=check_timing(work, box, args), runs=[])
        short = suite(5, 2, short=True)
        sample = HERE/"short.jsonl"
        require(sample.read_bytes() == encode(short), "stale short trace")
        copyfile(sample, work/sample.name)
        check = call(work, *cmd, "--engine", engine, "--events", sample.name)
        require(json.loads(check.splitlines()[-1]) ==
                dict(engine=engine, status="ok", events=len(short), checked=len(short)-1), "short")
        replay_rows = []
        for host, device in CLOCKS:
            rows = suite(host, device)
            rejected = faults(work, cmd, engine, rows)
            result = simulate(work, cmd, engine, host, device, rows)
            report["runs"].append(result | dict(faults=rejected))
            replay_rows.extend(rows)
        if synth:
            report["hardware"] = hardware(work, cmd, replay_rows)
        return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("--jit", type=Path, help="fully static LLVM build")
    cli.add_argument("--simulation-only", action="store_true")
    args = cli.parse_args()
    report = exercise(args.compiler, "interpreter", not args.simulation_only)
    report["engines"] = ["interpreter"]
    if args.jit:
        second = exercise(args.jit, "orc", False)
        require(second == {k: report[k] for k in ("timing", "runs")}, "different ORC results")
        report["engines"].append("orc")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
