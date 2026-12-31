"""Replay the sealed migration, injected errors, and both preserved first drafts."""
from experiments.holdout import submitted
import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from .check import costs, first_error, inputs, model_trace, rtl_trace, specialize, widths
from .oracle import DELAY_SIZES, PEAK_SIZES, PIN_FAULTS, TIMING_FAULTS, delay, peak

HERE = Path(__file__).parent


def compare(work, compiler, model, rtl, params, rows, status="sampled"):
    vectors = work / "vectors.jsonl"
    vectors.write_text(inputs(rows))
    out = work / "bound.v"
    cmd = [sys.executable, "-m", "xumi_tools", "rtl_ip", model, "--rtl", rtl,
           "--module", rtl.stem, "--compiler", compiler, "--sim", vectors, "--out", out]
    if params != {"W": 5, "T": 3}:
        cmd += specialize(params)
    proc = subprocess.run(cmd, capture_output=True, text=True)
    assert proc.returncode == {"sampled": 0, "mismatch": 1, "error": 2}[status], proc
    report = json.loads(proc.stdout)
    assert report["status"] == status and out.exists() == (status == "sampled"), report
    if status == "sampled":
        read, written = widths(rtl.stem, params)
        expected = {}
        for direction, pins in [("input", dict(clk=1, **read)), ("output", written)]:
            for pin, width in pins.items():
                signed = rtl.stem == "gated_delay" and pin in {"sample", "reading"}
                expected[pin] = dict(direction=direction, width=width, signed=signed)
        assert report["ports"] == expected and report["parameters"] == params, report
        assert report["samples"] == len(rows) and report["top"] == "xumi_bound_" + rtl.stem
        err = first_error(rows, rtl_trace(work, rtl, params, rows, out))
        assert err is None, err
        out.unlink()
    return report


def faults(work, compiler, rtl, model):
    params = dict(W=5, T=3)
    rows = list(delay(5, 3))
    broken = work / rtl.name
    markers = {"parameter": ("E_PARAM", "T"), "direction": ("tag", "no driver"),
               "width": ("E_PORT", "tag", "width"), "sign": ("E_PORT", "sample", "signed")}
    for name, (old, new) in PIN_FAULTS.items():
        source = rtl.read_text().replace(old, new)
        broken.write_text(source)
        msg = compare(work, compiler, model, broken, params, rows, "error")["error"]
        assert all(word in msg for word in markers[name]), msg
        print(name, msg.splitlines()[0])
        if name == "direction":
            # Isolate direction from the undriven-output error in the original mutation.
            broken.write_text(source.replace("endmodule", "assign tag = 0;\nendmodule"))
            msg = compare(work, compiler, model, broken, params, rows, "error")["error"]
            assert all(word in msg for word in ("E_PORT", "tag", "input", "output")), msg
            print("direction (driven)", msg)
    for name, (old, new) in TIMING_FAULTS.items():
        broken.write_text(rtl.read_text().replace(old, new))
        i, phase, diffs = first_error(rows, rtl_trace(work, broken, params, rows))
        first = compare(work, compiler, model, broken, params, rows, "mismatch")["first"]
        assert first["sample"] == i and first["phase"] == phase and first["view"] == "rtl", first
        assert first["inputs"] == rows[i-1][0], first
        assert diffs[first["signal"]] == (first["expected"], first["actual"]), first
        print(name, first)


def migrate(work, compiler):
    rtl = HERE / "delay/gated_delay.sv"
    model = rtl.with_suffix(".xum")
    for w, t in DELAY_SIZES:
        params = dict(W=w, T=t)
        rows = list(delay(w, t))
        for trace in (model_trace(compiler, model, params, rows), rtl_trace(work, rtl, params, rows)):
            err = first_error(rows, trace)
            assert err is None, (params, err)
        compare(work, compiler, model, rtl, params, rows)
        print("gated_delay", params, len(rows))
    print("gated_delay FF/logic (RTL, Xumi)", costs(work, compiler, rtl, model))
    faults(work, compiler, rtl, model)


def edits(work, compiler):
    rtl = HERE / "edit/peak.v"
    old = rtl.with_suffix(".xum")
    manual, tool = [submitted(HERE / "answers") / arm / "1/peak.xum" for arm in ("manual", "tool")]
    source = old.read_text()
    for model in (manual, tool):
        assert model.read_text().startswith(source[:source.index("        next")])
        assert model.read_text().endswith(source[source.index("        drive"):])
    for w in PEAK_SIZES:
        params = dict(W=w)
        rows = list(peak(w))
        err = first_error(rows, model_trace(compiler, old, params, rows))
        assert err == (2, "after", {"changed": (0, 1)}), err
        err = first_error(rows, rtl_trace(work, rtl, params, rows))
        assert err is None, err
        for model in (manual, tool):
            err = first_error(rows, model_trace(compiler, model, params, rows))
            assert err is None, (model, params, err)
        compare(work, compiler, tool, rtl, params, rows)
        print("peak", params, len(rows))
    print("peak FF/logic (RTL, manual, tool)", costs(work, compiler, rtl, manual, tool))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="target/release/xumi")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        migrate(Path(temp), args.compiler)
        edits(Path(temp), args.compiler)
