"""Measure local and shared edits on a seven-file TinyTpu V1 session (Linux)."""
import argparse
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import platform
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ...interconnect.edits import clean, normalized
from ...stage5.runner import edit
from ...stage7d.check_session import request
from ...stage7d.edits import finish, launch
from ...stage7d.interactive import percentiles
from ...stage7d.long_session import CACHE, apply, encode
from ...stage7d.measure import digest
from ..pe.edits import points_to
from .oracle import vectors
from .project import LIBS, project

TOP, ARRAY, PE = "TinyTpu.xdl", "Array4.xdl", "Pe.xdl"
ACTIVE = {"TinyTpu", *LIBS}
BUILD = dict(version=1, top=TOP, libs=[name + ".xdl" for name in LIBS])
EVENTS = BUILD | dict(events="full.jsonl")


def add_lanes(word, amounts):
    """Wrap each 32-bit sum independently, including -1 + 1."""
    return sum((((word >> (32*i)) + delta) & 0xffffffff) << (32*i)
               for i, delta in enumerate(amounts))


def offset(rows, shared=False):
    """First job only. The extra 1 in pe12 travels one row per edge."""
    for event, row in enumerate(rows, 1):
        out = row["expect"].copy()
        t = (event - 4) // 2  # Launch at event 4. Hold through the falling edge.
        if t >= 0:
            partial, results = [], []
            for r in range(4):
                for c in range(4):
                    local = c == 2 and 1 <= r <= t + 1
                    # Each row adds one more unit after the preceding row has filled.
                    partial.append(int(local) + (min(t + 1, r + 1) if shared else 0))
                    total = int(c == 2) + (4 if shared else 0)
                    results.append(total if t >= 9 + r + c else 0)
            out["dbg_psum"] = add_lanes(out["dbg_psum"], partial)
            out["dbg_south"] = add_lanes(out["dbg_south"], partial[12:])
            out["c_buf"] = add_lanes(out["c_buf"], results)
        yield dict(inputs=row["inputs"], expect=out)


def stimulus(rows):
    return {EVENTS["events"]: "".join(encode(row) + "\n" for row in rows)}


def schedule(files):
    rows = list(islice(vectors(), 34))  # Reset and the complete negative-identity job.
    initial = files | stimulus(rows)
    yield "check", initial, BUILD, set()
    yield "replay", initial, EVENTS, set()
    pin = "psum_in = pe02.psum_out"
    array = edit(files[ARRAY], pin, pin + " +% 1")
    local = initial | {ARRAY: array} | stimulus(offset(rows))
    yield "local", local, EVENTS, {"TinyTpu", "Array4"}
    yield "stale", initial | {ARRAY: array}, EVENTS, "E_MISMATCH"
    yield "update_vectors", local, EVENTS, set()
    pe = edit(files[PE], "psum_in +% extended", "(psum_in +% extended) +% 1")
    shared = local | {PE: pe} | stimulus(offset(rows, shared=True))
    changed = {"TinyTpu", "Array4", "Pe"}
    yield "shared", shared, EVENTS, changed
    broken = edit(array, pin + " +% 1", "psum_in = pe02.act_out")
    yield "bad_pin", shared | {ARRAY: broken}, EVENTS, "E_TYPE"
    yield "repair", shared, EVENTS, set()
    yield "restore", initial, EVENTS, changed


def verify(reply, files, req, expected):
    rows = [json.loads(line) for line in files[EVENTS["events"]].splitlines()]
    trace = [dict(event=i, after=row["expect"]) for i, row in enumerate(rows, 1)]
    if isinstance(expected, str):
        d = reply.get("diagnostic")
        if reply["ok"] is not False or not d or d["code"] != expected:
            raise ValueError(f"expected {expected}, got {d}")
        src, dst = d["primary"], d["secondary"]
        if expected == "E_TYPE":
            prefix = "weight_in = row_weight1, act_in = pe11.act_out, psum_in = pe02."
            if (d["instance"] != "TinyTpu.array4.pe12" or "trace" in reply
                    or src["file"] != ARRAY or not points_to(files, src, prefix, "act_out")
                    or dst["file"] != PE or not points_to(files, dst, "in act_in: uint[8] @core, in", "psum_in")
                    or "expected Uint(32), got Uint(8) for pe12.psum_in" not in d["message"]):
                raise ValueError(f"wrong binding diagnostic: {d}")
        else:
            # pe12 is lane 6. No other partial sum has changed on this edge.
            first = dict(index=4, kind="event", phase="after", signal="dbg_psum",
                         expected=0, actual=1 << 192, inputs=rows[3]["inputs"])
            if (encode(d["event"]) != encode(first) or d["instance"] != "TinyTpu"
                    or src["file"] != TOP or not points_to(files, src, "drive dbg_psum = array4.", "dbg_psum")
                    or dst["file"] != req["events"] or dst["line"] != 4
                    or encode(reply["trace"]) != encode(trace[:3])):
                raise ValueError(f"wrong first difference: {d}")
        return dict(diagnostic=d)
    replay = "events" in req
    if (reply["ok"] is not True or reply["top"] != "TinyTpu"
            or sorted(reply["rebuilt"]) != sorted(expected)
            or sorted(reply["reused"]) != sorted(ACTIVE - expected)
            or reply["timing_rebound"] is not bool(expected)
            or reply["plan_reused"] is not (replay and not expected)):
        raise ValueError(f"incorrect build or reuse: {reply.get('diagnostic') or expected}")
    if replay:
        trace.append(dict(engine="interpreter", status="ok", events=34, checked=34))
        if len(rows) != 34 or encode(reply["trace"]) != encode(trace):
            raise ValueError("stale or incomplete replay")
    elif "trace" in reply:
        raise ValueError("unexpected simulation on check")
    return {key: reply[key] for key in CACHE}


def measure(binary, folder, warm, rounds):
    project(folder, binary)
    sources = {name: (folder / name).read_text() for name in [TOP, *BUILD["libs"]]}
    steps = list(schedule(sources))
    previous = steps[0][1]
    apply(folder, sources, previous)
    verify(request(warm, EVENTS), previous, EVENTS, ACTIVE)
    checks = {}
    samples = {label: dict(cold=[], warm=[]) for label, *_ in steps}
    for i in range(rounds):
        for label, files, req, expected in steps:
            apply(folder, previous, files)
            previous = files
            if i % 2 == 0:
                reference, cold_ns = clean(binary, files, req)
            start = perf_counter_ns()
            reply = request(warm, req)
            warm_ns = perf_counter_ns() - start
            if i % 2:
                reference, cold_ns = clean(binary, files, req)
            checked = verify(reply, files, req, expected)
            if normalized(reply) != reference:
                raise ValueError(f"round {i+1} {label}: warm and cold results differ")
            response = sha256(reference.encode()).hexdigest()
            if not i:
                checks[label] = dict(checked, snapshot_sha256=sha256(encode([files, req]).encode()).hexdigest(),
                                     response_sha256=response)
            elif response != checks[label]["response_sha256"]:
                raise ValueError(f"round {i+1} {label}: result differs from first round")
            samples[label]["cold"].append(cold_ns)
            samples[label]["warm"].append(warm_ns)
    return dict(events=34, schedule=checks, times_ns=samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=101)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    binary = args.compiler.resolve(strict=True)
    if args.rounds < 1 or (args.json and args.json.resolve() == binary):
        parser.error("choose positive rounds and a separate output path")
    identity = digest(binary)
    with TemporaryDirectory() as tmp, launch(tmp, [binary, "--session-v1"]) as warm:
        try:
            result = measure(binary, Path(tmp), warm, args.rounds)
            finish(warm, 1)  # Intentional stale expectation and wrong pin width.
        finally:
            if warm.poll() is None:
                warm.kill()
    if digest(binary) != identity:
        raise ValueError("compiler changed during replay")
    for label, pairs in result["times_ns"].items():
        for mode, values in pairs.items():
            print(label, mode, "p50,p95 (ns)", *percentiles(values))
    if args.json:
        cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                   if line.startswith("model name"))
        result.update(compiler=identity, cpu=cpu, kernel=platform.release(),
                      python=platform.python_version(), rounds=args.rounds)
        args.json.write_text(json.dumps(result, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
