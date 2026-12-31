"""Compare coupled routing projects with independent pre/post-edge transaction traces."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.baselines.runner import replay_hw
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage7a.runner import check_ports
from experiments.stage13.hardware import logic
from experiments.stage62mul.__main__ import inventory
from experiments.stage78lang import require
from experiments.stage91.widths.cost import FORMATS, run_xumi
from experiments.syntax.verify_rtl import check_language, run, write_dut
from . import collector, window

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
SHAPES = ROOT / "experiments/stage96"


def hardware(work, case, fmt, reader, source, fault=None):
    if fmt in ("sv", "v"):
        write_dut(work, source, fmt)
    else:
        (work / ("dut." + fmt)).write_text(source)
    run(work, "yosys", "-q", "-p",
        f"{reader} dut.{fmt}; hierarchy -check -top {case.name}; proc; check -assert; "
        "write_verilog -noattr raw.v; synth -flatten -noabc; check -assert; scc -expect 0; "
        "write_json cells.json; write_verilog -noattr mapped.v")
    top = json.loads((work / "cells.json").read_text())["modules"][case.name]
    check_ports(top, case.inputs, case.outputs)
    if fmt not in ("sv", "v"):
        check_language(work, "v", "raw")
        (work / "raw.v").replace(work / "dut.v")
    replay_hw(work, case, "sv" if fmt == "sv" else "v", fault)
    check_language(work, "v", "mapped")
    (work / "mapped.v").replace(work / "dut.v")
    replay_hw(work, case, "v", fault)
    return logic(top)


def project(work, exe, case, explicit):
    stem = case.name + ".xum"
    text = (HERE / stem).read_text()
    cmd = [exe, stem]
    notice = False
    if case.name == "pair":
        cmd += ["--lib", ROOT / "experiments/stdlib/trial/XRoundRobin.xum"]
    elif case.name == "collector":
        shutil.copytree(HERE / "lib", work / "lib")
        cmd += ["--library-root", "lib"]
    else:
        for name in ("crossbar", "sum_tree", "pipeline", "slot"):
            shutil.copy(SHAPES / (name + ".xum"), work)
            cmd += ["--lib", name + ".xum"]
        if explicit:
            text = edit(text, "import std.numeric\n", "")
            code = text[text.index("        inst boundary"):text.index("        let frame")]
            text = edit(text, code, (HERE / "explicit.xum.in").read_text())
        else:
            cmd += ["--library-root", ROOT / "stdlib"]
            p = case.params
            width = p["W"] + max(1, (p["M"] - 1).bit_length()) + 1
            notice = (width, p["Q"]) not in ((9, 8), (13, 8))
    (work / stem).write_text(text)
    for key, value in case.params.items():
        cmd += ["-P", f"{key}={value}"]
    return cmd, notice


def faults(work, cmd, case, notice):
    if case.name == "collector":
        changes = [
            ("early", "lib/demo/arbitrate.xum", "ready ? following : inclusive", "following",
             (3, "before", "winner", 16, 1)),
            ("reversed", "collector.xum", "bit_at(mux.winner, i)", "bit_at(mux.winner, N-1-i)",
             (2, "before", "payload", 155, 0)),
        ]
    else:
        changes = [
            ("wrap", "window_sum.xum", "boundary.saturated", "boundary.low_bits",
             (4, "after", "delta", 127, 189)),
            ("omit_last", "sum_tree.xum", "let node[N + i] = cat(zeros, slice(words, W * (i + 1) - 1, W * i))",
             "if i == N-1 { let node[N + i]: uint[W + bits(N - 1)] = 0 } "
             "else { let node[N + i] = cat(zeros, slice(words, W * (i + 1) - 1, W * i)) }",
             (4, "after", "clipped", 1, 0)),
            ("ignore_stop", "window_sum.xum", "stop = stop", "stop = 0",
             (12, "before", "space", 0, 1)),
        ]
    found = {}
    for name, path, old, new, fault in changes:
        file = work / path
        source = file.read_text()
        file.write_text(edit(source, old, new))
        p = subprocess.run([*cmd, "--sim", "vectors.jsonl"], cwd=work,
                           capture_output=True, timeout=30, text=True)
        mismatch = re.search(r"E_MISMATCH: sample (\d+) phase=(before|after) signal=(\w+) "
                             r"expected=(\d+) actual=(\d+)", p.stderr)
        require(p.returncode == 1 and mismatch, (name, p.stderr[:500]))
        number, phase, signal, wanted, got = mismatch.groups()
        require((int(number), phase, signal, int(wanted), int(got)) == fault, (name, mismatch.group()))
        require(len(p.stdout.splitlines()) + 1 == int(number), (number, name))
        require(case.vectors[int(number)-1][2 if phase == "before" else 1][signal] == int(wanted)
                and wanted != got, (signal, name))
        found[name] = dict(file=path, line=source[:source.index(old)].count("\n") + 1,
                           mismatch=mismatch.group())
        for fmt, reader in FORMATS.items():
            artifact = run_xumi(work, *cmd, "--emit", fmt, notice=notice)
            hardware(work, case, fmt, reader, artifact, fault)
        file.write_text(source)
    return found


def exercise(work, exe, case, counts, explicit, inject):
    cmd, notice = project(work, exe, case, explicit)
    (work / "vectors.jsonl").write_text(vectors_text(case))
    ir = json.loads(run_xumi(work, *cmd, "--emit", "ir", notice=notice))
    data = inventory(ir)
    require(data["state_bits"] == case.state_bits, (case.key, data["registers"]))
    result = dict(params=case.params, samples=len(case.vectors), state=data["state_bits"],
                  instances=len(data["instances"]), notice=notice, coverage=counts)
    if inject:
        result["faults"] = faults(work, cmd, case, notice)
    verify_trace(case, run_xumi(work, *cmd, "--sim", "vectors.jsonl", notice=notice))
    result["cost"] = {
        fmt: hardware(work, case, fmt, reader,
                      run_xumi(work, *cmd, "--emit", fmt, notice=notice))
        for fmt, reader in FORMATS.items()
    }
    return result


def rejects(exe):
    found = {}
    for name, args, expected in (
        ("missing_root", [], "E_IMPORT"),
        ("empty", ["--library-root", "lib", "-P", "N=0"], "E_PARAM"),
        ("policy", ["--library-root", "lib", "-P", "P=3"], "E_CONSTRAINT"),
    ):
        p = subprocess.run([exe, "collector.xum", *args, "--emit", "v"], cwd=HERE,
                           capture_output=True, timeout=30, text=True)
        require(p.returncode == 1 and not p.stdout and expected in p.stderr, (name, p))
        found[name] = p.stderr.strip()
    return found


def projects():
    for n, w in ((1, 1), (2, 8), (3, 8), (5, 8), (9, 17)):
        for p in (1, 2):
            yield (*collector(n, w, p), False, (n, p) == (5, 2))
    yield (*collector(2, 8, 2, pair=True), False, False)
    for point in ((1, 1, 1, 1, 1), (5, 3, 6, 8, 3), (3, 5, 9, 8, 5), (4, 4, 7, 10, 2)):
        for explicit in (False, True):
            yield (*window(*point), explicit, not explicit and point[0] == 5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve()
    run_xumi(HERE, exe, "collector.xum", "--library-root", "lib", "-P", "N=6", "--emit", "v",
            notice=True)
    report = dict(rejected=rejects(exe), coverage_notice="N=6", cases={})
    for case, counts, explicit, inject in projects():
        key = case.key + ("_explicit" if explicit else "")
        with TemporaryDirectory() as tmp:
            result = exercise(Path(tmp), exe, case, counts, explicit, inject)
        print(key, result["samples"], result["cost"]["v"], flush=True)
        report["cases"][key] = result
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
