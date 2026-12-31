"""Compare fresh CLI and changing stimuli on separate already-compiled sessions."""

import argparse
from contextlib import ExitStack
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
from tempfile import TemporaryDirectory

from .cases import workloads
from .edits import launch
from .engine_cases import lengths, series
from .measure import digest, run, verify, version
from .orc_feedback import BATCH, MODES, ORDERS, exchange, request, stop
from .orc_measure import unique_fields
from .sampling import sources

ROUNDS = 12
SHORT = 102  # 17 complete rotations of the six orders
FIELDS = ("case", "samples", "round", "mode", "vector_sha256",
          "previous_samples", "cli_ns", "session_ns", "peak_kib")


def schedule(sizes, rounds, short):
    """A measured request always follows a different input on the same plan."""
    yield sizes[1], 0
    for r in range(1, short+1):
        if r <= rounds:
            for n in sizes:
                yield n, r
        else:
            yield sizes[0], r
            if r < short:
                yield sizes[1], 0


def order(index, position, number):
    return ORDERS[(index+position+number-1) % len(ORDERS)]


def stimuli(case, work, extended=False):
    streams = {}
    for n, sha, want in series(case, work, extended):
        text = (work / "checked.jsonl").read_bytes()
        if sha256(text).hexdigest() != sha or len(want) != 2:
            raise ValueError("invalid stimulus or reference")
        trace = {k: b"[" + data[:-1].replace(b"\n", b",") + b"]}\n" for k, data in want.items()}
        streams[n] = text, sha, want, trace
    if tuple(streams) != lengths(case, extended):
        raise ValueError("wrong replay lengths")
    return streams


def trials(index, case, tools, work, rounds, short, extended=False):
    streams = stimuli(case, work, extended)
    sizes = lengths(case, extended)
    path = work / "checked.jsonl"
    with ExitStack() as sessions:
        clients = {}
        for mode in MODES:
            binary = tools["standalone" if mode == "static" else "compiler"]
            engine = "orc" if mode == "orc" else "interpreter"
            cmd = case.args(binary) + ["--sim", path.name, "--engine", engine,
                                       "--batch-size", str(BATCH)]
            process = launch(work, [binary, "--session-v1"])
            sessions.callback(stop, process)
            clients[mode] = cmd, process, request(case, engine), engine
        previous = None
        for n, r in schedule(sizes, rounds, short):
            text, sha, want, trace = streams[n]
            if n == previous:
                raise ValueError("unchanged input in V1 test")
            # Rewrite the same path outside both timers. Every client must read
            # the current file and return a complete, freshly initialized trace.
            path.write_bytes(text)
            for mode in order(index, sizes.index(n), r):
                cmd, process, message, engine = clients[mode]
                if r:
                    stdout, stderr, elapsed, peak = run(cmd, work)
                    verify("rust", stdout, stderr, want[engine], n)
                warm = exchange(process, message, trace[engine], previous is not None)
                if r:
                    yield dict(case=case.name, samples=n, round=r, mode=mode,
                               vector_sha256=sha, previous_samples=previous, cli_ns=elapsed,
                               session_ns=warm, peak_kib=peak)
            if digest(path) != sha:
                raise ValueError("changed input during measurement")
            previous = n


def sweep(cases, extended):
    return [case for case in cases if not extended or case.name == "rig"]


def measure(path, tools, rounds, short, extended=False):
    cases = workloads() + workloads("extended")
    cpu = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    meta = dict(rounds=rounds, short=short, batch=BATCH, cpus=sorted(os.sched_getaffinity(0)),
                kernel=platform.release(), python=platform.python_version(), processor=cpu,
                version=version(tools["compiler"], "--version"), sources=sources(cases),
                time=version(tools["time_sha256"], "--version"),
                **{k: digest(p) for k, p in tools.items()})
    if extended:
        meta["extended"] = True
    if meta["compiler"] == meta["standalone"] or version(tools["standalone"], "--version") != meta["version"]:
        raise ValueError("expected two builds of the same version")
    with TemporaryDirectory() as tmp, path.open("w", newline="") as f:
        writer = csv.DictWriter(f, FIELDS, lineterminator="\n")
        writer.writeheader()
        for i, case in enumerate(sweep(cases, extended)):
            writer.writerows(trials(i, case, tools, Path(tmp), rounds, short, extended))
            f.flush()
            print(case.name, rounds, "full sweeps and", short-rounds, "extra short trials matched", flush=True)
    if sources(cases) != meta["sources"] or any(digest(p) != meta[k] for k, p in tools.items()):
        raise ValueError("tools or sources changed during measurement")
    meta["csv_sha256"] = digest(path)
    path.with_suffix(".json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")


def valid_rounds(rounds, short):
    return (type(rounds) is type(short) is int and 0 < rounds <= short
            and not rounds % len(ORDERS) and not short % len(ORDERS))


def read_case(reader, index, name, hashes, rounds, short):
    sizes = tuple(hashes)
    result = {(name, n): {mode: [] for mode in MODES} for n in sizes}
    previous = None
    for n, r in schedule(sizes, rounds, short):
        if r:
            for mode in order(index, sizes.index(n), r):
                row = next(reader, {})
                fields = [name, str(n), str(r), mode, hashes[n], str(previous)]
                if (None in row or [row.get(k) for k in FIELDS[:6]] != fields
                        or any(not re.fullmatch("[1-9][0-9]*", row[k] or "") for k in FIELDS[-3:])):
                    raise ValueError(f"invalid {name} {n} round {r} mode {mode}")
                result[name, n][mode].append({k: int(row[k]) for k in FIELDS[-3:]})
        previous = n
    return result


def validate(path, *, source=Path):
    meta = json.loads(path.with_suffix(".json").read_text(), object_pairs_hook=unique_fields)
    cases = workloads() + workloads("extended")
    rounds, short = meta["rounds"], meta["short"]
    extended = meta.get("extended", False)
    if (type(extended) is not bool or not valid_rounds(rounds, short) or rounds < ROUNDS
            or (short != rounds if extended else short < SHORT)
            or meta["compiler"] == meta["standalone"]
            or any(not re.fullmatch("[0-9a-f]{64}", meta[k])
                   for k in ("compiler", "standalone", "time_sha256"))
            or not all(meta[k] for k in ("cpus", "processor", "python", "kernel", "version", "time"))
            or meta["sources"] != sources(cases, source=source) or meta["batch"] != BATCH
            or meta["csv_sha256"] != digest(path)):
        raise ValueError("invalid environment, trials or archive digest")
    groups = {}
    with TemporaryDirectory() as tmp, path.open() as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError("bad length sweep header")
        for i, case in enumerate(sweep(cases, extended)):
            hashes = {n: sha for n, sha, _ in series(case, Path(tmp), extended)}
            groups.update(read_case(reader, i, case.name, hashes, rounds, short))
        if next(reader, None) is not None:
            raise ValueError("extra length sweep measurements")
    return groups


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--standalone", type=Path)
    cli.add_argument("--rounds", type=int, default=ROUNDS)
    cli.add_argument("--short", type=int)
    cli.add_argument("--extended", action="store_true", help="repeat 2N and measure 4N for Rig")
    cli.add_argument("--csv", type=Path, required=True)
    args = cli.parse_args()
    if args.extended and args.short is not None:
        cli.error("the extended sweep does not include a short check")
    if args.short is None:
        args.short = args.rounds if args.extended else SHORT
    if (not args.compiler or not args.standalone or args.csv.suffix != ".csv"
            or not valid_rounds(args.rounds, args.short)):
        cli.error("supply two binaries, a CSV file and positive multiples of six, short >= rounds")
    tools = dict(compiler=args.compiler.resolve(strict=True),
                 standalone=args.standalone.resolve(strict=True), time_sha256=Path("/usr/bin/time"))
    for target in (args.csv, args.csv.with_suffix(".json")):
        if target.exists() and any(target.samefile(p) for p in tools.values()):
            cli.error("output would overwrite a binary")
    args.csv.parent.mkdir(parents=True, exist_ok=True)
    measure(args.csv, tools, args.rounds, args.short, args.extended)
    if args.rounds >= ROUNDS and (args.short >= SHORT or args.extended):
        print(len(validate(args.csv)), "lengths verified")


if __name__ == "__main__":
    main()
