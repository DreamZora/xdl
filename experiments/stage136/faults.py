"""One pin fault at a time, exact first differences plus source diagnostics."""
from collections import Counter, deque
import re
import subprocess

from ..stage94.check import run
from .bench import ROOT, bench
from .oracle import Recorder


def inject(name, rows):
    sent = False
    for i, (inputs, before, after) in enumerate(rows):
        p = inputs.copy()
        if name == "swap_flags":
            p["a_last"], p["a_error"] = p["a_error"], p["a_last"]
        elif name == "other_tag":
            p["b_tag"] = p["a_tag"]
        elif name == "short_tag":
            p["a_tag"] &= 31
        elif name == "ignore_stop":
            p["stop"] = 0
        elif name == "lost_take" and not sent and before["valid"] and p["clk_dst"] and p["take"]:
            p["take"] = 0
            sent = True
        elif name == "miss_reset" and i == 414:
            p["rst_n"] = 1
        elif name == "lost_clock" and not sent and after["valid"]:
            p["clk_dst"] = 0
            sent = True
        yield p, before, after


def first_difference(rows):
    for i, (p, before, after) in enumerate(rows):
        if not p["rst_n"]:
            dut = Recorder()
            accepted, ordered = [deque(), deque()], deque()
        stop, take = p["stop"], p["take"]
        for phase, expected in (("pre", before), ("post", after)):
            if phase == "post" and p["rst_n"]:
                offers = []
                for lane in "ab":
                    word = tuple(p[f"{lane}_{k}"] for k in ("data", "tag", "error", "last"))
                    offers.append((i, word) if p["v" + lane] else None)
                dut.edge((p["clk_src"], p["clk_dst"]), stop, take, offers,
                         Counter(), accepted, ordered)
            current = dut.sample(stop, take)
            for pin, value in expected.items():
                if current[pin] != value:
                    return i, phase, pin, value, current[pin]
    raise ValueError("fault did not affect the trace")


def difference(work):
    proc = subprocess.run(["vvp", "sim"], cwd=work, text=True, capture_output=True, timeout=90)
    match = re.search(r"^FATAL: tb.sv:\d+: Trial step=(\d+) (pre|post)\.(\w+) "
                      r"expected=(\w+) actual=(\w+)$", proc.stdout, re.MULTILINE)
    if proc.returncode != 1 or not match:
        raise RuntimeError((work, proc.returncode, proc.stdout, proc.stderr))
    i, phase, pin, expected, actual = match.groups()
    return int(i), phase, pin, int(expected, 16), int(actual, 16)


def pins(work, rows):
    result = {}
    for name in ("swap_flags", "other_tag", "short_tag", "ignore_stop", "lost_take",
                 "miss_reset", "lost_clock"):
        altered = list(inject(name, rows))
        expected = first_difference(altered)
        bench(work, True, altered)
        actual = difference(work)
        if actual != expected:
            raise ValueError((name, expected, actual))
        result[name] = actual
    bench(work, True, rows)
    if f"PASS Trial {len(rows)}" not in run(work, "vvp", "sim"):
        raise ValueError("pin recovery failed")
    return result


# Both Scala submissions connect the entire Bundle. To omit one field,
# deliberately replace that connection with three partial assignments.
OMIT = {
    "xdl": (", last = a_last", ""),
    "veryl": ("buf_a.last = a_last;", ""),
    "chisel": ("bufA := a", "bufA.data := a.data; bufA.tag := a.tag; bufA.error := a.error"),
    "spinal": ("aBuf := a", "aBuf.data := a.data; aBuf.tag := a.tag; aBuf.error := a.error"),
}
MISSING = {
    "xdl": ("front.last", "front.missing"),
    "veryl": ("head.last", "head.missing"),
    "chisel": ("output.last", "output.missing"),
    "spinal": ("Mux(valid, head,", "Mux(valid, head.missing,"),
}


def diagnostic(work, lang, edit, rows):
    trial, = (ROOT / lang / "after").glob("Trial.*")
    source = trial.read_text()
    old, new = edit[lang]
    if source.count(old) != 1:
        raise ValueError(old)
    src = work / "source"
    src.mkdir(parents=True)
    (src / trial.name).write_text(source.replace(old, new))
    proc = subprocess.run(["sh", ROOT / "build.sh", lang, src, work], text=True, timeout=90,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    (work / "build.log").write_text(proc.stdout)
    if edit is MISSING:
        expected = dict(xdl="E_FIELD: unknown field missing", veryl="unknown_member",
                        chisel="value missing is not a member of Sample",
                        spinal="value missing is not a member of Capture")[lang]
    else:
        expected = dict(xdl="E_FIELD: missing field Item.last",
                        spinal="UNASSIGNED REGISTER (toplevel/src_running_aBuf_last").get(lang)
    if expected:
        if proc.returncode != 1 or expected not in proc.stdout or (work / "Trial.sv").exists():
            raise ValueError((work, proc.returncode, proc.stdout))
        return dict(rejected=True, diagnostic=expected)
    if proc.returncode:
        raise ValueError((work, proc.returncode, proc.stdout))
    bench(work, True, rows)
    run(work, "iverilog", "-g2012", "-s", "testbench", "-o", "sim", "Trial.sv", "tb.sv")
    first = difference(work)
    if first != (45, "post", "last", 1, 0):
        raise ValueError((lang, first))
    return dict(rejected=False, first=first)
