"""External acceptance against the pre-registered source-independent oracle."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from time import perf_counter_ns

from ..oracle import ports, require

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[1]) / "check"
TOP = "PatchTop"
FILES = ("PatchTop.xdl", "PatchBank.xdl", "PatchFlow.xdl")
FORMATS = ("sv", "v", "rtlil", "gates")
SEAL = "9488370021bc3ffa06958f5c248d715eceb306b8ce49ef2224e8231babc9cb3b"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, obj):
    path.write_text(json.dumps(obj, sort_keys=True, indent=2)+"\n")


def run(folder, label, *args, code=0):
    profile = label in ("events", *("emit-"+fmt for fmt in FORMATS))
    if profile:
        rss = folder/(label+".rss")
        args = ["/usr/bin/time", "-q", "-f", "%M", "-o", rss, *args]
    start = perf_counter_ns()
    proc = subprocess.run(args, cwd=folder, capture_output=True, timeout=120)
    elapsed = perf_counter_ns()-start
    (folder/(label+".stdout")).write_bytes(proc.stdout)
    (folder/(label+".stderr")).write_bytes(proc.stderr)
    require(proc.returncode == code, (folder, label, proc.returncode, proc.stderr[-700:]))
    if profile:
        write(folder/(label+".profile"), dict(ns=elapsed, peak_kib=int(rss.read_text())))
    return proc.stdout.decode(), proc.stderr.decode()


def command(exe):
    return [exe, FILES[0], "--lib", FILES[1], "--lib", FILES[2]]


def stimuli(work, rows):
    # Separate input changes from both transitions even on the inactive edge.
    samples = []
    events = []
    for i, (inputs, after, before) in enumerate(rows):
        samples.append(dict(inputs=inputs, expect=after, **({"before": before} if i else {})))
        events.extend(dict(inputs=dict(inputs, clk=clk)) for clk in (0, 1, 0))
    for stem, records in [("samples", samples), ("events", events)]:
        (work/(stem+".jsonl")).write_text("".join(json.dumps(r)+"\n" for r in records))


def expected(rows):
    return [pins for _, after, before in rows for pins in (before, after, after)]


def bitstring(number, width):
    require(type(number) is int and 0 <= number < 1 << width, (number, width))
    return format(number, f"0{width}b")


def known(record, widths):
    require(set(record) == set(widths), "unknown or missing output")
    pins = {}
    for key, width in widths.items():
        value, mask = record[key]["value"], record[key]["known"]
        require(value & ~mask == 0, "non-canonical unknown bit")
        pins[key] = "".join(bit if valid == "1" else "x" for bit, valid in
                            zip(bitstring(value, width), bitstring(mask, width), strict=True))
    return pins


def observe(trace, widths, rows):
    require(len(trace) == 3*len(rows), "incomplete replay")
    for i, (actual, wanted) in enumerate(zip(trace, expected(rows), strict=True)):
        for key, width in widths.items():
            bits = actual[key]
            if bits != bitstring(wanted[key], width):
                return [i//3+1, ("before", "after", "falling")[i%3], key, wanted[key],
                        bits if "x" in bits or "z" in bits else int(bits, 2)]
    return None


def interpret(work, exe, modified, rows, changed=None):
    text, err = run(work, "events", *command(exe), "--events", "events.jsonl", "--known-bits")
    results = [json.loads(line) for line in text.splitlines()]
    n = len(rows)*3
    require(not err and results.pop() == dict(status="ok", checked=0, events=n, engine="interpreter"),
            "explicit event completion")
    outputs = ports(modified)[1]
    trace = []
    for i, record in enumerate(results, 1):
        require(record["event"] == i, i)
        trace.append(known(record["after"], outputs))
    if changed is not None:
        first = observe(trace, outputs, changed)
        require(first is None, (work, "mutated model", first))
    return observe(trace, outputs, rows)


def implicit(work, exe, orc, rows):
    args = ["--sim", "samples.jsonl", "--batch-size", "47"]
    # A synchronous clear implemented in next-state data logic is not a
    # declared reset. Determine --sim eligibility *before* trying that path.
    sig, err = run(work, "domain", *command(exe), "--emit", "signature")
    domain, = json.loads(sig)["domains"].values()
    require(not err and (domain["clock"], domain["edge"]) == ("clk", "rising"), domain)
    if domain["reset"] is None:
        text, err = run(work, "sim", *command(exe), *args, code=1)
        require(not text and "E_TARGET: interpreter requires combinational logic or one edge "
                "with synchronous reset" in err, err)
        result = dict(implicit=dict(status="rejected", diagnostic=err.strip()))
    else:
        text, err = run(work, "sim", *command(exe), *args)
        lines = [json.loads(line) for line in text.splitlines()]
        require(not err and lines.pop() == dict(engine="interpreter", status="ok", checked=len(rows),
                                               samples=len(rows)), "implicit completion")
        for i, (sample, (_, after, before)) in enumerate(zip(lines, rows, strict=True), 1):
            require(sample == dict(sample=i, before=before if i > 1 else None, after=after), (i, sample))
        result = dict(implicit=dict(status="ok", samples_sha256=digest(work/"sim.stdout")))
    if orc is None:
        return dict(**result, orc="not_run")
    text, err = run(work, "orc", *command(orc), *args, "--engine", "orc", code=1)
    require(not text and "E_TARGET: LLVM ORC does not support memory cells" in err, err)
    return dict(**result, orc=err.strip())
