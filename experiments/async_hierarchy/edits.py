"""Pair a fresh V1 process with a persistent one on the same saved files (Linux)."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..interconnect.edits import clean, normalized
from ..stage5.runner import edit
from ..stage7d.check_session import request
from ..stage7d.edits import finish, launch
from ..stage7d.interactive import percentiles
from ..stage7d.long_session import apply, encode
from .__main__ import SOURCE, vectors

TOP, LEAF = "Pipeline.xum", "Stage.xum"
BOTH = {"Pipeline", "Stage"}
BUILD = dict(version=1, top=TOP, libs=[LEAF])
EVENTS = BUILD | dict(events="events.jsonl")


def schedule():
    files = {name: (SOURCE / name).read_text() for name in (TOP, LEAF)}
    # Keep sources and events separate. Only change stimulus expectations
    # when the shared child resets to one instead of zero.
    rows = list(vectors(True, False))
    initial = files | {"events.jsonl": "".join(encode(row) + "\n" for row in rows)}
    yield "check", initial, BUILD, set()
    yield "replay", initial, EVENTS, set()
    changed = edit(files[LEAF], "held: uint[2] = 0", "held: uint[2] = 1")
    history, last = [None] * 3, None
    for row in rows:
        p = row["inputs"]
        if not p["rst_n"]:
            history = [1, 1, 3]
        elif last == 0 and p["clk"] and p["run"]:
            history = [p["data_in"], *history[:2]]
        row["expect"] = dict(zip(("first", "second", "data_out"), history, strict=True))
        last = p["clk"]
    modified = files | {LEAF: changed, "events.jsonl": "".join(encode(row) + "\n" for row in rows)}
    yield "leaf", modified, EVENTS, BOTH
    yield "mismatch", modified | {LEAF: edit(changed, "async low", "sync low")}, EVENTS, None
    yield "repair", modified, EVENTS, set()
    yield "restore", initial, EVENTS, BOTH


def verify(reply, req, files, rebuilt):
    if rebuilt is None:
        d = reply["diagnostic"]
        if (reply["ok"] is not False or d["code"] != "E_RESET" or d["instance"] != "Pipeline.a"
                or d["primary"]["file"] != TOP or d["secondary"]["file"] != LEAF):
            raise ValueError(f"wrong failure: {d}")
        return
    replay = "events" in req
    if (reply["ok"] is not True or sorted(reply["rebuilt"]) != sorted(rebuilt)
            or sorted(reply["reused"]) != sorted(BOTH - rebuilt)
            or reply["plan_reused"] is not (replay and not rebuilt)):
        raise ValueError(f"incorrect reuse: {reply}")
    if replay:
        rows = files[req["events"]].splitlines()
        expected = [dict(event=i, after=json.loads(row)["expect"]) for i, row in enumerate(rows, 1)]
        expected.append(dict(checked=len(rows), engine="interpreter", events=len(rows), status="ok"))
        if encode(reply["trace"]) != encode(expected):
            raise ValueError("stale or incomplete replay")


def measure(binary, folder, warm, rounds):
    steps = list(schedule())
    initial = steps[0][1]
    apply(folder, {}, initial)
    verify(request(warm, EVENTS), EVENTS, initial, BOTH)
    previous = initial
    result = {label: dict(cold=[], warm=[]) for label, *_ in steps}
    for i in range(rounds):
        for label, files, req, rebuilt in steps:
            apply(folder, previous, files)
            previous = files
            if i % 2 == 0:
                reference, cold_ns = clean(binary, files, req)
            start = perf_counter_ns()
            reply = request(warm, req)
            warm_ns = perf_counter_ns() - start
            if i % 2:
                reference, cold_ns = clean(binary, files, req)
            verify(reply, req, files, rebuilt)
            if normalized(reply) != reference:
                raise ValueError(f"round {i+1} {label}: warm and cold results disagree")
            result[label]["cold"].append(cold_ns)
            result[label]["warm"].append(warm_ns)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--rounds", type=int, default=101)
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.rounds < 1 or (args.json and args.json.resolve() == binary):
        cli.error("choose positive rounds and a separate report path")
    digest = sha256(binary.read_bytes()).hexdigest()
    with TemporaryDirectory() as tmp, launch(tmp, [binary, "--session-v1"]) as warm:
        try:
            samples = measure(binary, Path(tmp), warm, args.rounds)
            finish(warm, 1)  # one intentional reset mismatch per round
        finally:
            if warm.poll() is None:
                warm.kill()
    if sha256(binary.read_bytes()).hexdigest() != digest:
        raise ValueError("compiler changed during replay")
    for label, pairs in samples.items():
        for mode, times in pairs.items():
            print(label, mode, "p50,p95 (ns)", *percentiles(times))
    if args.json:
        cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                   if line.startswith("model name"))
        report = dict(compiler=digest, cpu=cpu, kernel=platform.release(), python=platform.python_version(),
                      rounds=args.rounds, times_ns=samples)
        args.json.write_text(json.dumps(report, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
