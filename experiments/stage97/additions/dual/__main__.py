"""Replay each circuit, including mutations, before and after generic synthesis."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage8b.hardware.audit import mapped
from experiments.stage91.state.__main__ import vectors, verify_trace
from experiments.stage91.state.cases import EXAMPLES, memories, replace_once
from experiments.stage91.state.replay import require, run, testbench
from experiments.syntax.verify_rtl import check_language, write_dut, yosys_read
from .oracle import CONFIGS, example


HERE = Path(__file__).resolve().parent
XUMI = Path(os.environ.get("XUMI_COMPILER", "target/release/xumi")).resolve()
FORMATS = ("v", "sv", "rtlil", "gates")
EARLY_RELEASE = (6, "ok_a")


def verify_hardware(work, case, top, target, source, fault):
    if target in ("v", "sv"):
        write_dut(work, source, target)
        read = yosys_read(target)
        design = "dut." + target
    else:
        (work / "design.il").write_text(source)
        read = "read_rtlil design.il"
        run(work, "yosys", "-q", "-p", read + "; write_verilog -noattr raw.v")
        check_language(work, "v", "raw")
        design = "raw.v"
    run(work, "yosys", "-q", "-p",
        read + f"; synth -flatten -top {top} -noabc; check -assert; scc -expect 0; "
        "delete t:\\$scopeinfo; write_json mapped.json; write_verilog -noattr net.v")
    check_language(work, "v", "net")
    for artifact in (design, "net.v"):
        run(work, "iverilog", "-g2012", "-s", "tb", "-o", "sim", artifact, "tb.v")
        output = run(work, "vvp", "sim").splitlines()
        diff = None
        for i, ((_, want), got) in enumerate(zip(case.events, output, strict=True), 1):
            if want != got:
                diff = (i, {pin for pin, a, b in zip(case.outputs.split(), want.split(), got.split(),
                                                     strict=True) if a != b})
                break
        if fault:
            require(diff and diff[0] == fault[0] and fault[1] in diff[1], (artifact, fault, diff))
        else:
            require(diff is None, (case.name, target, artifact, diff))
    return mapped(json.loads((work / "mapped.json").read_text())["modules"][top])


def run_case(work, case, path, fault=None):
    libs = ("--library-root", path.parent / "lib") if path.name == "lookup_pair.xum" else ()
    cmd = (XUMI, path, *libs, *case.args)
    top = path.stem if libs else "Ram"
    (work / "events.jsonl").write_text(vectors(case, True)[0])
    sim = (*cmd, "--events", "events.jsonl", "--known-bits")
    if fault:
        bad = subprocess.run(sim, cwd=work, capture_output=True, text=True, timeout=20)
        needle = f"E_MISMATCH: event {fault[0]} signal={fault[1]} "
        require(bad.returncode > 0 and needle in bad.stderr, (needle, bad.stderr))
        require(len(bad.stdout.splitlines()) == fault[0] - 1, bad.stdout)
    else:
        verify_trace(case, run(work, *sim), True)
    (work / "tb.v").write_text(testbench(case))
    costs = {}
    for fmt in FORMATS:
        source = run(work, *cmd, "--emit", fmt)
        if libs and fmt in ("v", "sv"):
            require(source.count("ASYNC_REG") == (0 if fault == EARLY_RELEASE else 1), fmt)
        costs[fmt] = verify_hardware(work, case, top, fmt, source, fault)
    return {"events": len(case.events), "mapped": costs}


def reject(work, cmd, reason):
    bad = subprocess.run((*cmd, "--emit", "signature"), cwd=work,
                         capture_output=True, text=True, timeout=20)
    match = re.search(r"lookup_pair.xum:(\d+):(\d+): (E_\w+)", bad.stderr)
    require(bad.returncode > 0 and not bad.stdout and match and match[3] == reason, bad.stderr)
    return match[0]


def mutations(work, path):
    case = example(path.read_text(), 8, 3)
    result = {"missing_root": reject(work, (XUMI, path), "E_IMPORT")}
    edits = {
        "two_acks": (" & !conflict", "", 15, "ok_b"),
        "lost_write": ("put_a[i] | put_b[i]", "put_a[i]", 21, "q_a"),
        "forward": ("? read_a[D - 1] : 0",
                    "? (valid_b & we_b & (addr_a == addr_b) ? data_b : read_a[D - 1]) : 0",
                    23, "q_a"),
    }
    bad_path = work / path.name
    shutil.copyfile(path, bad_path)
    shutil.copytree(path.parent / "lib", work / "lib")
    store = work / "lib/trial/dual_rw.xum"
    original = store.read_text()
    for name, (old, new, index, pin) in edits.items():
        store.write_text(replace_once(original, old, new))
        run_case(work, case, bad_path, (index, pin))
        result[name] = {"event": index, "signal": pin}
    store.write_text(original)
    bad_path.write_text(replace_once(case.xumi, "async_sync", "async"))
    result["mixed_release"] = reject(work, (XUMI, bad_path, "--library-root", work / "lib"), "E_RESET")
    for layer in (store, store.with_name("table_word.xum")):
        layer.write_text(replace_once(layer.read_text(), "async_sync", "async"))
    run_case(work, case, bad_path, EARLY_RELEASE)
    result["early_release"] = {"event": 6, "signal": "ok_a"}
    return result


def main():
    with TemporaryDirectory(prefix="xumi-dual-") as tmp:
        work = Path(tmp)
        path = HERE / "lookup_pair.xum"
        native = next(c for c in memories() if c.name == "read_old")
        result = {"read_old": run_case(work, native, EXAMPLES / "storage/ram.xum")}
        for w, d in CONFIGS:
            case = example(path.read_text(), w, d)
            record = run_case(work, case, path)
            for cost in record["mapped"].values():
                require(cost["flops"] == (d + 2) * w + 5, (case.name, cost))
            result[case.name] = record
        result["errors"] = mutations(work, path)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
