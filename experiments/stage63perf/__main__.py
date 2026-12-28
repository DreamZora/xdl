"""Measure a one-field reset budget edit in fresh and persistent V1 processes."""
import argparse
from contextlib import ExitStack
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from xdl_tools.coverage import require
from xdl_tools.project import digest
from ..mac.oracle import SOURCES
from ..stage54perf.__main__ import host
from ..stage63cross import HERE as MAC

HERE = Path(__file__).resolve().parent
DESIGN = HERE.parents[1]/"examples/stage61"
PROJECTS = {"Mac2": (SOURCES, MAC/"board.xdlt", "rst", "clk", 96),
            "EventMeter": ((DESIGN/"EventMeter.xdl", DESIGN/"Toggle.xdl"),
                           DESIGN/"budgets.xdlt", "tx_rst", "tx_clk", 6)}
COLS = ["file-hot", "inline-hot", "file-fresh", "inline-fresh"]
FORMATS = ["ir", "sv", "v", "rtlil", "gates"]


def order(i):
    # An edit, then a restoration. Both directions see all four combinations.
    files = ("file", "inline")
    modes = ("hot", "fresh")
    if i % 4 in (1, 2):
        files = files[::-1]
    if i % 8 in (0, 1, 6, 7):
        modes = modes[::-1]
    return [f"{name}-{mode}" for mode in modes for name in files]


def fixture(work, task, style):
    paths, board, pin, clock, _ = PROJECTS[task]
    work.mkdir()
    for path in paths[1:]:
        (work/path.name).write_bytes(path.read_bytes())
    clause = f"reset {pin} relative rising({clock}) min 100ps max 200ps"
    if task == "EventMeter":
        clause += "\n    reset rx_rst relative rising(rx_clk) min 100ps max 200ps"
    top = paths[0].read_text()
    marker = ") {\n"
    require(marker in top, "missing module header")
    inline = "    timing { "+clause+" }" if style == "inline" else "\n"*clause.count("\n")
    text = top.replace(marker, marker+inline+"\n", 1)
    external = board.read_text()
    if style == "file":
        external = external.rstrip().removesuffix("}")+"    "+clause+"\n}\n"
    files = {paths[0].name: text, "board.xdlt": external}
    for key, value in files.items():
        (work/key).write_text(value)
    key = paths[0].name if style == "inline" else "board.xdlt"
    contents = files[key]
    require(contents.count(clause) == 1, "bad edit")
    query = dict(version=1, top=paths[0].name, libs=[p.name for p in paths[1:]], timing=["board.xdlt"])
    return (work/key, (contents, contents.replace("max 200ps", "max 300ps", 1)), query)


def encode(query, hardware=False):
    return (json.dumps(dict(query, emit=["timing"]+(FORMATS if hardware else [])))+"\n").encode()


def fresh(cmd, work, payload):
    start = perf_counter_ns()
    run = subprocess.run(cmd, cwd=work, input=payload, timeout=10, capture_output=True)
    elapsed = perf_counter_ns()-start
    require(run.returncode == 0 and not run.stderr, run.stdout[:500])
    return elapsed, run.stdout


def hot(proc, payload):
    start = perf_counter_ns()
    proc.stdin.write(payload)
    proc.stdin.flush()
    raw = proc.stdout.readline()
    return perf_counter_ns()-start, raw


def identity(value):
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def validate(task, style, phase, reply, expected, rebuilt):
    paths, _, pin, clock, bits = PROJECTS[task]
    require(reply["ok"] and reply["timing_rebound"] and reply["rebuilt"] == rebuilt, "cache change")
    require(sorted(reply["reused"]+rebuilt) == sorted(p.stem for p in paths), "missing definition")
    timing = reply["artifacts"]["timing"]
    row, = [r for r in timing["io_budgets"] if r["port"] == pin]
    require(not timing["unconstrained_io"] and not timing["unconstrained_clocks"]
            and row["max_ns"] == ("3/10" if phase else "1/5") and row["min_ns"] == "1/10"
            and row["clock"] == clock and row["register_bits"] == bits, "stale timing")
    for budget in timing["io_budgets"]:
        if budget.get("reset"):
            source, = budget.pop("sources")
            require(source["file"] == ("board.xdlt" if style == "file" else paths[0].name),
                    "wrong budget source")
    require(identity(timing) == expected, "different checks")


def sample(root, cmd, task, rounds):
    cases, sessions, hardware, timing, replies, rows = {}, {}, {}, {}, {}, []
    paths = PROJECTS[task][0]
    all_defs = [p.stem for p in reversed(paths)]
    with ExitStack() as stack:
        for style in ("file", "inline"):
            work = root/(task+"-"+style)
            path, texts, query = fixture(work, task, style)
            payload = encode(query)
            cases[style] = path, texts, payload
            for phase in (1, 0):
                path.write_text(texts[phase])
                _, raw = fresh(cmd, work, encode(query, True))
                reply = json.loads(raw)
                require(reply["ok"], raw[:500])
                artifacts = reply["artifacts"]
                proof = {fmt: identity(artifacts[fmt]) for fmt in FORMATS}
                if not hardware:
                    hardware = proof
                require(hardware == proof, "different output")
                report = artifacts["timing"]
                for row in report["io_budgets"]:
                    if row.get("reset"):
                        row.pop("sources")
                value = identity(report)
                require(timing.setdefault(phase, value) == value, "timing mismatch")
            proc = subprocess.Popen(cmd, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE)
            sessions[style] = stack.enter_context(proc)
            require(hot(proc, payload)[1] == fresh(cmd, work, payload)[1], "first request mismatch")

        for i in range(-8, rounds):
            phase = int(i % 2 == 0)
            for path, texts, _ in cases.values():
                path.write_text(texts[phase])
            row = {}
            for key in order(i):
                style, mode = key.split("-")
                path, _, payload = cases[style]
                elapsed, raw = (hot(sessions[style], payload) if mode == "hot"
                                else fresh(cmd, path.parent, payload))
                cache = key, phase
                if cache not in replies:
                    reply = json.loads(raw)
                    changes = all_defs if mode == "fresh" else ([task] if style == "inline" else [])
                    validate(task, style, phase, reply, timing[phase], changes)
                    replies[cache] = raw
                require(raw == replies[cache], "response drift")
                row[key] = elapsed
            if i >= 0:
                rows.append([row[k] for k in COLS])
        for style in sessions:
            for phase in (0, 1):
                cold = json.loads(replies[style+"-fresh", phase])
                warm = json.loads(replies[style+"-hot", phase])
                cold.update({key: warm[key] for key in ("rebuilt", "reused")})
                require(warm == cold, "different warm response")
        for proc in sessions.values():
            out, err = proc.communicate(timeout=10)
            require(not out and not err and proc.returncode == 0, "session error")
    witnesses = {f"{k}/{p}": [len(v), sha256(v).hexdigest()] for (k, p), v in replies.items()}
    return dict(hardware=hardware, timing=timing, responses=witnesses, ns=rows, summary=summary(rows))


def summary(rows):
    result = {}
    for key, values in zip(COLS, zip(*rows, strict=True), strict=True):
        center = median(values)
        result[key] = dict(p50=center, p95=sorted(values)[math.ceil(.95*len(values))-1],
                           mad=median(abs(x-center) for x in values))
    for index, mode in ((0, "hot"), (2, "fresh")):
        ratios = [row[index+1]/row[index] for row in rows]
        result[mode] = dict(ratio=round(median(ratios), 4), inline_longer=sum(r > 1 for r in ratios))
    return result


def sources():
    return {str(path.relative_to(HERE.parents[1])): digest(path)
            for paths, board, *_ in PROJECTS.values() for path in (*paths, board)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", default="target/release/xdl", type=Path)
    cli.add_argument("--cpu", required=True, type=int)
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    exe = args.compiler.resolve(strict=True)
    record = dict(host=host(args.cpu), compiler=digest(exe), columns=COLS, inputs=sources())
    with TemporaryDirectory() as folder:
        for task in PROJECTS:
            record[task] = sample(Path(folder), [exe, "--session-v1"], task, 120)
            print(task, record[task]["summary"])
    record["host"]["load_end"] = os.getloadavg()
    require(record["compiler"] == digest(exe), "compiler changed")
    require(record["inputs"] == sources(), "source changed")
    with args.out.open("x") as out:
        print(json.dumps(record, separators=(",", ":")), file=out)


if __name__ == "__main__":
    main()
