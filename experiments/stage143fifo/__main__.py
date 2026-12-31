"""Test wide atomic frames crossing two clocks without splitting their bus."""
import argparse
import json
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage96.runner import EMIT, session
from experiments.stage141events.__main__ import encode, invoke, sandbox
from .hardware import hardware
from .oracle import calendar

HERE = Path(__file__).resolve().parent


def layout(ir, n, w, depth):
    defs = ir["definitions"]
    top = defs["acquire"]
    unit = top["instances"]["path"]["definition"]
    require(unit.startswith("std$stream$$crossing$"), unit)
    leaf = defs[unit]
    bits = n * (w + 8)
    frame = leaf["type_parameters"]["T"]
    require(frame["shape"] == [n] and frame["width"] == bits and frame["name"] == "Frame", frame)
    sample = frame["element_layout"]
    require(sample["name"] == "Sample" and sample["fields"] == [
        dict(name="sensor", type="uint[4]", low=w + 4, width=4),
        dict(name="offset", type=f"sint[{w}]", low=4, width=w),
        dict(name="tag", type="uint[4]", low=0, width=4),
    ], sample)
    for definition in (top, leaf):
        for port in ("src_data", "dst_data"):
            require(definition["signals"][port]["layout"] == frame, port)
    for port in ("bridge$head", "bridge$data"):
        require(leaf["signals"][port]["layout"] == frame, port)
    slots = leaf["memories"]["bridge$slots"]
    require((slots["width"], slots["depth"], slots["image"]) == (bits, depth, None), slots)


def simulate(work, compiler, engine, params, design, events, fault):
    # A separate cold observation checks every known bit before the first reset.
    opts = [arg for key, value in params.items() for arg in ("-P", f"{key}={value}")]
    cmd = [*sandbox(compiler, work), "acquire.xum", "--library-root", "lib", "--engine", engine, *opts]
    raw = invoke([*cmd, "--events", "cold", "--known-bits"])
    cold = list(map(json.loads, raw.splitlines()))
    for event, (_, outputs) in enumerate(events, 1):
        expected = {pin: dict(known=(1 << w) - 1, value=outputs[pin]) for pin, w in design.outputs.items()}
        require(cold[event] == dict(event=event + 1, after=expected), (engine, event, cold[event]))
    require(cold[0] == dict(event=1, after=dict.fromkeys(design.outputs, dict(known=0, value=0))), cold[0])
    count = len(events)
    require(cold[1 + count:] == [dict(engine=engine, events=count + 1, checked=count + 1, status="ok")],
            cold[-1])
    if params["W"] == 56:
        short = invoke([*cmd, "--events", "short.jsonl"])
        require(json.loads(short.splitlines()[-1]) == dict(engine=engine, events=19, checked=19, status="ok"),
                "short replay")

    src = work / "acquire.xum"
    body = src.read_text()
    wrong = body.replace("array Frame[N]: Sample", "array Frame[N]: Sample\n    array Other[N]: Sample")
    wrong = wrong.replace("T = Frame", "T = Other")
    swap = body.replace("channel_id = last.sensor", "channel_id = last.tag")
    swap = swap.replace("ticket = last.tag", "ticket = last.sensor")
    good = dict(version=1, top=src.name, library_roots=["lib"], params=params, events="events", engine=engine)
    mistyped = dict(good, overlays={str(src): wrong})
    swapped = dict(good, overlays={str(src): swap})
    expected = [dict(event=i, after=o) for i, (_, o) in enumerate(events, 1)]
    expected.append(dict(engine=engine, events=count, checked=count, status="ok"))
    first, rejected, failed, fixed, hot = session(work, compiler, [good, mistyped, swapped, good, good])
    for reply in first, fixed, hot:
        require(reply["ok"] and reply["trace"] == expected, reply.get("diagnostic"))
    require(hot["plan_reused"], "did not reuse restored plan")
    diag = rejected["diagnostic"]
    require(diag["code"] == "E_TYPE" and all(t in diag["message"] for t in ("Frame", "Other")), diag)
    diag = failed["diagnostic"]
    require(diag["code"] == "E_MISMATCH" and
            tuple(diag["event"][k] for k in ("index", "signal", "expected", "actual")) == fault, diag)
    require(failed["trace"] == expected[:fault[0] - 1], "incorrect prefix")
    return swap


def run(work, compiler, jit, n, w, depth, *, simulation_only=False, baseline=None):
    design, events, totals = calendar(n, w, depth)
    params = dict(N=n, W=w, D=depth)
    data = encode(dict(inputs=i, expect=o) for i, o in events)
    (work / "events").write_bytes(data)
    start = dict(inputs=dict.fromkeys(design.inputs, 0), expect=dict.fromkeys(design.outputs))
    (work / "cold").write_bytes(encode([start]) + data)
    fault = next((i, "channel_id", row["channel_id"], row["ticket"])
                 for i, (_, row) in enumerate(events, 1) if row["channel_id"] != row["ticket"])
    swap = simulate(work, compiler, "interpreter", params, design, events, fault)
    if jit:
        simulate(work, jit, "orc", params, design, events, fault)
    req = dict(version=1, top="acquire.xum", params=params, library_roots=["lib"], emit=EMIT)
    requests = [req]
    if w == 56:
        requests.append(dict(req, overlays={str(work / "acquire.xum"): swap}))
    replies = session(work, compiler, requests)
    layout(replies[0]["artifacts"]["ir"], n, w, depth)
    report = dict(width=design.outputs["dst_data"], depth=depth, events=len(events), totals=totals,
                  engines=["interpreter", "orc"] if jit else ["interpreter"], first=fault)
    if baseline:
        prior = session(work, baseline, requests)
        for old, new in zip(prior, replies, strict=True):
            for fmt in ("ir", "sv", "v", "rtlil", "gates"):
                require(old["artifacts"][fmt] == new["artifacts"][fmt], (params, fmt, "baseline changed"))
        report["baseline_matched"] = True
    if not simulation_only:
        report["hardware"] = hardware(design, events, replies[0]["artifacts"])
        if w == 56:
            hardware(design, events[:fault[0]], replies[1]["artifacts"], fault)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path)
    parser.add_argument("--library-root", type=Path, default=Path("stdlib"))
    parser.add_argument("--simulation-only", action="store_true", help="skip external synthesis and VVP")
    parser.add_argument("--baseline", type=Path, help="compare IR and four hardware artifacts to an older compiler")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        copytree(args.library_root, work / "lib")
        for name in ("acquire.xum", "short.jsonl"):
            copyfile(HERE / name, work / name)
        for cfg in [(8, 24, 4), (8, 56, 4), (9, 49, 2)]:
            report = run(work, args.compiler.resolve(), args.jit and args.jit.resolve(), *cfg,
                         simulation_only=args.simulation_only, baseline=args.baseline and args.baseline.resolve())
            print(json.dumps(report), flush=True)
