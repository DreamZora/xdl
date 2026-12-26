"""Compare a live PeRow edit sequence with a fresh V1 process per request (Linux)."""
import argparse
from hashlib import sha256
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
from ...syntax.verify_rtl import ROOT
from .oracle import vectors

TOP, PE, MUL = "PeRow.xdl", "Pe.xdl", "Mul8.xdl"
ACTIVE = {"PeRow", "Pe", "Mul8"}
BUILD = dict(version=1, top=TOP, libs=[PE, MUL])
EVENTS = BUILD | dict(events="row.jsonl")


def offset(rows, both=False):
    # Horizontal neighbours share registered activations, never partial sums.
    # +1 at the right input, optionally +1 at each PE's result register.
    previous, active = None, False
    for row in rows:
        p = row["inputs"]
        if not p["rst_n"]:
            active = False
        elif previous == 0 and p["clk"]:
            active = True
        previous = p["clk"]
        out = row["expect"].copy()
        if active:
            for i, delta in enumerate((1, 2) if both else (0, 1)):
                name = f"psum_out{i}"
                out[name] = (out[name] + delta) % (1 << 32)
        yield dict(inputs=p, expect=out)


def stimulus(rows):
    return {"row.jsonl": "".join(encode(row) + "\n" for row in rows)}


def schedule():
    examples = ROOT / "examples"
    files = {f: (examples / "tiny_tpu" / f).read_text() for f in (TOP, PE)}
    files[MUL] = (examples / "mac" / MUL).read_text()
    rows = list(vectors("PeRow", quick=True))
    initial = files | stimulus(rows)
    yield "check", initial, BUILD, set()
    yield "replay", initial, EVENTS, set()
    top = edit(files[TOP], "psum_in = psum1", "psum_in = psum1 +% 1")
    right = initial | {TOP: top} | stimulus(offset(rows))
    yield "right", right, EVENTS, {"PeRow"}
    yield "stale", initial | {TOP: top}, EVENTS, "E_MISMATCH"
    yield "update_vectors", right, EVENTS, set()
    pe = edit(files[PE], "psum_in +% extended", "(psum_in +% extended) +% 1")
    shared = right | {PE: pe} | stimulus(offset(rows, both=True))
    yield "shared", shared, EVENTS, {"PeRow", "Pe"}
    broken = shared | {PE: edit(pe, "async low", "sync low")}
    yield "bad_reset", broken, EVENTS, "E_RESET"
    yield "repair", shared, EVENTS, set()
    yield "restore", initial, EVENTS, {"PeRow", "Pe"}


def points_to(files, location, prefix, token):
    """A matching pin on the other instance is still the wrong source span."""
    lines = files[location["file"]].splitlines()
    if not 1 <= location["line"] <= len(lines):
        return False
    line = lines[location["line"] - 1]
    start = location["column"] - 1
    end = location["end_column"] - 1
    return 0 <= start < end <= len(line) and line[:start].strip() == prefix and line[start:end] == token


def verify(reply, files, req, expected):
    rows = [json.loads(line) for line in files["row.jsonl"].splitlines()]
    trace = [dict(event=i, after=row["expect"]) for i, row in enumerate(rows, 1)]
    if isinstance(expected, str):
        d = reply.get("diagnostic")
        if reply["ok"] is not False or not d or d["code"] != expected or d["primary"]["file"] != TOP:
            raise ValueError(f"expected {expected}, got {d}")
        if expected == "E_RESET":
            if (d["instance"] != "PeRow.left" or d["secondary"]["file"] != PE or "trace" in reply
                    or not points_to(files, d["primary"], "inst left = Pe(clk = clk, rst_n =", "rst_n")
                    or not points_to(files, d["secondary"], "domain core =", "rising")):
                raise ValueError(f"wrong reset mismatch: {d}")
        else:
            # Event 4 is the first active edge after reset. Right weight is zero.
            i = 4
            first = dict(index=i, kind="event", phase="after", signal="psum_out1",
                         expected=33, actual=34, inputs=rows[i-1]["inputs"])
            if (encode(d["event"]) != encode(first) or d["instance"] != "PeRow"
                    or not points_to(files, d["primary"], "drive psum_out1 = right.", "psum_out")
                    or d["secondary"]["file"] != req["events"] or d["secondary"]["line"] != i
                    or encode(reply["trace"]) != encode(trace[:i-1])):
                raise ValueError(f"wrong first difference: {d}")
        return dict(diagnostic=d)
    replay = "events" in req
    if (reply["ok"] is not True or reply["top"] != "PeRow"
            or sorted(reply["rebuilt"]) != sorted(expected)
            or sorted(reply["reused"]) != sorted(ACTIVE - expected)
            or reply["timing_rebound"] is not bool(expected)
            or reply["plan_reused"] is not (replay and not expected)):
        raise ValueError(f"incorrect build or reuse: {reply}")
    if replay:
        trace.append(dict(engine="interpreter", status="ok", events=len(rows), checked=len(rows)))
        if encode(reply["trace"]) != encode(trace):
            raise ValueError("stale or incomplete replay")
    return {key: reply[key] for key in CACHE}


def measure(binary, folder, warm, rounds):
    steps = list(schedule())
    initial = steps[0][1]
    apply(folder, {}, initial)
    verify(request(warm, EVENTS), initial, EVENTS, ACTIVE)
    previous, checks = initial, {}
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
            if i == 0:
                checks[label] = dict(checked, snapshot_sha256=sha256(encode([files, req]).encode()).hexdigest(),
                                     response_sha256=sha256(reference.encode()).hexdigest())
            elif sha256(reference.encode()).hexdigest() != checks[label]["response_sha256"]:
                raise ValueError(f"round {i+1} {label}: result differs from first round")
            samples[label]["cold"].append(cold_ns)
            samples[label]["warm"].append(warm_ns)
    return dict(events=len(initial["row.jsonl"].splitlines()), schedule=checks, times_ns=samples)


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
            finish(warm, 1)  # Intentional stale vectors and incompatible reset each round.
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
