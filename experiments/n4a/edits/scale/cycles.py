"""Exercise V1 guards and 1,000 alternating source edits per large hierarchy."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ....conv.edits.session import memory_kib, session
from ....stage7d.check_session import request
from ....stage7d.long_session import apply, encode
from ....stage7d.measure import digest
from . import TOP, circuit, layout, stimulus


def design(size, mixed):
    lanes = layout(size, mixed)
    files = circuit(lanes)
    msg = dict(version=1, top="Tree.xum", libs=sorted(files.keys()-{"Tree.xum"}), emit=["sv"])
    rows, files["run.jsonl"] = stimulus(lanes)
    files["clock.xumt"] = "timing for Tree { clock clk = 10ns }\n"
    return files, rows, msg


def pair(work, compiler, warm, msg, expected=None):
    with session(work, compiler, errors=bool(expected)) as cold:
        clean = request(cold, msg)
    cached = request(warm, msg)
    if expected:
        if (cached["ok"] is not False or encode(clean) != encode(cached)
                or cached["diagnostic"]["code"] != expected or "artifacts" in cached):
            raise ValueError(f"incorrect {expected} or different cold and warm diagnostics")
    elif (cached["ok"] is not True or clean["ok"] is not True
          or cached["artifacts"] != clean["artifacts"] or cached.get("trace") != clean.get("trace")):
        raise ValueError("different clean and cached results")
    return cached


def boundary(work, compiler, warm, timing, legacy_records=False):
    low = 65536 if timing else (102292 if legacy_records else 110365)
    extra = dict(timing=["clock.xumt"]) if timing else dict(sim="run.jsonl")
    prior = {}
    records = []
    for size in (low, low+1, low):
        files, rows, msg = design(size, False)
        apply(work, prior, files)
        prior = files
        reason = ("E_LIMIT" if timing else "E_TARGET") if size != low else None
        response = pair(work, compiler, warm, msg | extra, reason)
        if reason:
            records.append(response["diagnostic"])
        else:
            if not timing and response["trace"][-1]["checked"] != len(rows):
                raise ValueError("not all samples checked")
            records.append(response["artifacts"]["sv"])
    if records[0] != records[2]:
        raise ValueError("failed to restore pre-limit hardware")
    return records[1]


def changes(work, compiler, warm, size, mixed, rounds):
    files, _, msg = design(size, mixed)
    path = work/"Tree.xum"
    apply(work, {}, files)
    a = files[path.name]
    b = circuit(layout(size, mixed), swap=True)[path.name]
    broken = a.replace("x = x0)", "x = unknown)")
    normal = pair(work, compiler, warm, msg)
    bad_clock = pair(work, compiler, warm, msg | dict(timing=["clock.xumt"]), "E_LIMIT")
    if size == 1000000:
        pair(work, compiler, warm, msg | dict(sim="run.jsonl"), "E_TARGET")
    else:
        pair(work, compiler, warm, msg | dict(sim="run.jsonl"))
    path.write_text(b)
    swap = pair(work, compiler, warm, msg)
    if normal["artifacts"] == swap["artifacts"]:
        raise ValueError("input exchange did not change SV")
    if size == 100000:
        d = pair(work, compiler, warm, msg | dict(sim="run.jsonl"), "E_MISMATCH")["diagnostic"]
        event = d["event"]
        if event["index"] != (6 if mixed else 2) or event["signal"] != "y0" or event["phase"] != "after":
            raise ValueError(f"incorrect input exchange event {event}")
    path.write_text(broken)
    error = pair(work, compiler, warm, msg, "E_NAME")
    path.write_text(a)
    pair(work, compiler, warm, msg)
    samples, use = [], {"0": memory_kib(warm)}
    seen = Counter()
    schedule = [(b, swap, "swap"), (broken, error, "error"), (b, swap, "repair"), (a, normal, "undo")]
    for n in range(rounds):
        source, target, label = schedule[n % len(schedule)]
        start = perf_counter_ns()
        path.write_text(source)
        answer = request(warm, msg)
        samples.append(perf_counter_ns()-start)
        if target["ok"]:
            rebuilt = [] if label == "repair" else [TOP]
            if (answer["ok"] is not True or answer["artifacts"] != target["artifacts"]
                    or answer["rebuilt"] != rebuilt):
                raise ValueError(f"{label}: incorrect build at edit {n+1}")
        elif answer != target:
            raise ValueError(f"different error at edit {n+1}")
        seen[label] += 1
        if (n+1) % 100 == 0 or n+1 == rounds:
            use[str(n+1)] = memory_kib(warm)
    return dict(edits=rounds, counts=seen, memory=use,
                rebuilt=seen["swap"]+seen["undo"], timing=bad_clock["diagnostic"]["code"],
                p50_ns=sorted(samples)[rounds//2-1], p95_ns=sorted(samples)[(rounds*95+99)//100-1])


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--legacy-records", action="store_true",
                     help="use the pre-stage-23 unshared literal budget")
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    report = dict(binary=digest(compiler), projects={})
    for timing in (False, True):
        with TemporaryDirectory() as tmp, session(Path(tmp), compiler, True) as warm:
            report["timing" if timing else "simulation"] = boundary(Path(tmp), compiler, warm, timing, args.legacy_records)
    for size in (100000, 1000000):
        for mixed in (False, True):
            with TemporaryDirectory() as tmp, session(Path(tmp), compiler, True) as warm:
                name = f"{size}/" + ("mixed" if mixed else "uniform")
                report["projects"][name] = changes(Path(tmp), compiler, warm, size, mixed,
                                                    4 if args.quick else 1000)
                print(name, flush=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
