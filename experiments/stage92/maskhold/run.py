"""Rebuild the sealed 73-bit holdout and two separate post-disclosure specializations."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory

from . import HERE, PACKAGE, SOURCES, WIDTHS, call, check, command, o, pinned, require_notice
from . import seal, source, workload
from .hardware import bench, check_fault, hardware, play
from .verify import audit, expected_trace, trace_hash


def tools(exe, orc):
    paths = {"xdl": (exe, "--version"), "orc": (orc, "--version")}
    paths.update({name: (Path(shutil.which(name)), "-V") for name in ("yosys", "iverilog", "vvp")})
    result = {}
    for name, (path, arg) in paths.items():
        p = command(HERE, [path, arg])
        result[name] = dict(sha256=o.sha(path.read_bytes()), version=(p.stdout or p.stderr).splitlines()[0])
    check(result["xdl"]["sha256"] != result["orc"]["sha256"], "expected separate ORC build")
    return result


def cli(work, exe, engine, width, style, trace, fault=None):
    args = [exe, *call(style, width), "--sim", "inputs.jsonl", "--batch-size", "64", "--engine", engine]
    result = command(work, args, code=int(fault is not None))
    raw = [json.loads(line) for line in result.stdout.splitlines()]
    if fault is not None:
        n, phase, key, want, got = fault
        marker = f"E_MISMATCH: sample {n} phase={phase} signal={key} expected={want} actual={got} "
        check(marker in result.stderr and len(result.stderr.strip().splitlines()) == 1,
              f"wrong failure {result.stderr[:250]}")
        expect = trace[:n-1]
    else:
        require_notice(result.stderr, width, style)
        expect = expected_trace(trace, engine)
    check(o.encode(raw) == o.encode(expect), f"{style} {engine} wrong trace")
    return trace_hash(raw)


def recover(work, exe, width, style, original, edits, trace, faults, emitted):
    # Send one line after the preceding reply. Each edit uses the same source path.
    req = dict(version=1, top=o.BASE, libs=[] if style == "inline" else ["std/XMaskMerge.xdl"],
               params={"W": width}, emit=["sv"], sim="inputs.jsonl")
    raw = o.encode(req)+"\n"
    evidence = {}
    p = subprocess.Popen([exe, "--session-v1"], cwd=work, text=True, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def timeout(*_):
        raise TimeoutError("stalled session")

    old = signal.signal(signal.SIGALRM, timeout)
    try:
        for name, edit in edits.items():
            for broken in (True, False):
                text = o.replace(original, edit) if broken else original
                (work/o.BASE).write_text(text)
                signal.alarm(30)
                p.stdin.write(raw)
                p.stdin.flush()
                line = p.stdout.readline()
                signal.alarm(0)
                check(line.endswith("\n"), "short reply")
                reply = json.loads(line)
                if broken:
                    n, phase, key, want, got = faults[name]
                    diag = reply["diagnostic"]
                    event = dict(index=n, signal=key, phase=phase, actual=got, expected=want,
                                 kind="sample", inputs=rows_input(work, n))
                    check(reply["ok"] is False and diag["code"] == "E_MISMATCH"
                          and diag["event"] == event and "artifacts" not in reply
                          and o.encode(reply["trace"]) == o.encode(trace[:n-1]), "V1 fault "+name)
                else:
                    observed = trace_hash(reply["trace"])
                    check(reply["ok"] is True and observed == trace_hash(expected_trace(trace, "interpreter"))
                          and o.sha(reply["artifacts"]["sv"].encode()) == emitted, "V1 repair "+name)
                    evidence[name] = dict(trace=observed, sv=emitted)
        p.stdin.close()
        check(p.wait(timeout=30) == 1 and not p.stderr.read() and not p.stdout.read(), "session status")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
        if p.poll() is None:
            p.kill()
            p.wait()
        for stream in (p.stdin, p.stdout, p.stderr):
            stream.close()
    return evidence


def rows_input(work, index):
    with (work/"inputs.jsonl").open() as stream:
        for _ in range(index):
            row = next(stream)
    return json.loads(row)["inputs"]


def run_one(width, exe, orc):
    rows, counts, faults, edits, text, trace = workload(width)
    results = {}
    with TemporaryDirectory(dir=HERE) as scratch:
        work = Path(scratch)
        (work/"std").mkdir()
        for name, key in SOURCES.items():
            (work/"std"/name).write_bytes(pinned(PACKAGE, key))
        (work/"inputs.jsonl").write_text(text)
        expected = bench(work, rows, width)
        engines = {"interpreter": exe, "orc": orc}
        for style in ("inline", "candidate", "logical"):
            original = source(style)
            (work/o.BASE).write_text(original)
            item = dict(source=o.sha(original.encode()), notice=style != "inline" and width != 32,
                        traces={e: cli(work, path, e, width, style, trace) for e,path in engines.items()})
            results[style] = item
            if style == "logical":
                continue
            item["hardware"] = hardware(work, exe, width, style, expected)
            item["mutations"] = {}
            for name, edit in edits.items():
                changed = o.replace(original, edit)
                (work/o.BASE).write_text(changed)
                negative = {e: cli(work, path, e, width, style, trace, faults[name])
                            for e,path in engines.items()}
                out = command(work, [exe, *call(style,width), "--emit", "sv", "-o", "bad.sv"])
                require_notice(out.stderr, width, style)
                trial = play(work, "bad.sv", expected)
                check_fault(trial, expected, faults[name], width)
                item["mutations"][name] = dict(source=o.sha(changed.encode()), prefix=negative, sv=trial)
            item["repaired"] = recover(work, exe, width, style, original, edits, trace, faults,
                                       item["hardware"]["sv"]["output"])
    print(width, len(rows), "samples", counts["writes"], "writes", flush=True)
    return dict(samples=len(rows), vectors=o.sha(text.encode()), stats=counts, faults=faults,
                styles=results, independent=width==o.W)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--orc", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jobs", type=int, choices=(1,2,3), default=1)
    cli_args = parser.parse_args()
    if not any([cli_args.compiler, cli_args.orc, cli_args.out]):
        audit(json.loads((HERE/"results.json").read_bytes()))
        print("holdout verified")
        return
    if not all([cli_args.compiler, cli_args.orc, cli_args.out]):
        parser.error("supply --compiler, --orc and --out together")
    exe, orc = (x.resolve(strict=True) for x in (cli_args.compiler, cli_args.orc))
    report = dict(tools=tools(exe, orc), seal=seal(), package=PACKAGE,
                  sources={name: o.sha(pinned(PACKAGE, key)) for name,key in SOURCES.items()})
    with ProcessPoolExecutor(max_workers=cli_args.jobs) as pool:
        workers = {str(w): pool.submit(run_one,w,exe,orc) for w in WIDTHS}
        report["widths"] = {name:job.result() for name,job in workers.items()}
    check(report["tools"] == tools(exe, orc), "changed tools")
    audit(report)
    with cli_args.out.open("x") as stream:
        print(json.dumps(report, sort_keys=True, indent=2), file=stream)


if __name__ == "__main__":
    main()
