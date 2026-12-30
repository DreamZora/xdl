"""Compare unsigned vs. signed calibrations and verify independently repaired windows."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import RUNTIME, isolated_run
from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage96.runner import EMIT, equal
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage140mathhold.__main__ import hardware, session
from .oracle import METERS, WINDOWS, meters, window

HERE = Path(__file__).resolve().parent


def same(left, right):
    for field in ("ok", "diagnostic", "artifacts", "trace"):
        require(left.get(field) == right.get(field), field)


def compare(run, work, top, configs, oracle, engine, exports):
    reqs, cases = [], []
    for config in configs:
        params = dict(zip("NWG" if top == "calibrate" else "NW", config, strict=True))
        inputs, outputs, rows = oracle(*config)
        cases.append((inputs, outputs, rows))
        path = f"{top}-{len(cases)}.jsonl"
        write_rows(work, rows, path)
        reqs.append(dict(version=1, top=f"{top}.xdl", params=params, engine=engine,
                         sim=path, emit=EMIT if exports else ["ir"]))
    # Rebuild with different widths, then undo and require a plan hit on unchanged input.
    replies = session(run, reqs + [reqs[0], reqs[0]])
    same(replies[-2], replies[0])
    same(replies[-1], replies[0])
    require(replies[-1]["plan_reused"] and not replies[-1]["rebuilt"], replies[-1]["rebuilt"])
    measurements = []
    for req, case, result in zip(reqs, cases, replies[:-2], strict=True):
        require(result["ok"], result.get("diagnostic"))
        fresh, = session(run, [req])
        same(result, fresh)
        inputs, outputs, rows = case
        exact = expected(rows)
        exact[-1]["engine"] = engine
        require(result["trace"] == exact, req["params"])
        ir = result["artifacts"]["ir"]
        for name, width in {**inputs, **outputs}.items():
            signal = ir["signals"][name]
            signed = name in ("pressure", "total_s")
            equal(signal["type"], f"{'sint' if signed else 'uint'}[{width}]", name)
        report = dict(params=req["params"], samples=len(rows), nodes=len(ir["nodes"]))
        if exports:
            report["hardware"] = hardware(work, top, result["artifacts"], *case)
        measurements.append(report)
    return measurements, reqs[0], replies[0]


def faults(source):
    return {
        "lost_sign": (edit(source, "out pressure: sint[S]", "out pressure: uint[S]"), "E_TYPE"),
        "short": (edit(source, "out flow_low: uint[W]", "out flow_low: uint[W - 1]"), "E_TYPE"),
        "inverted": (edit(source, "bit_at(active, i)", "!bit_at(active, i)"), "E_MISMATCH"),
    }


def rejected(run, req, good, changes):
    result = {}
    for name, (text, code) in changes.items():
        bad = dict(req, overlays={f"/project/{req['top']}": text})
        first, wrong, restored = session(run, [req, bad, req], 1)
        cold, = session(run, [bad], 1)
        same(first, good)
        same(restored, good)
        same(wrong, cold)
        diag = wrong["diagnostic"]
        equal(diag["code"], code, name)
        at = diag["primary"]
        equal(at["file"], req["top"], name)
        token = text.splitlines()[at["line"]-1][at["column"]-1:at["end_column"]-1]
        result[name] = dict(code=code, at=at, token=token)
        if code == "E_MISMATCH":
            event = diag["event"]
            witness = {k: event[k] for k in ("index", "phase", "signal", "expected", "actual")}
            equal(witness, dict(index=1, phase="after", signal="total", expected=651, actual=0), name)
            result[name]["event"] = witness
        else:
            require(token and not wrong.get("trace") and not wrong.get("artifacts"), name)
    return result


def check(work, exe, arm, static, exports):
    run = isolated_run(work, exe, runtime=() if static else RUNTIME)
    engine = "orc" if static else "interpreter"
    source = (HERE / arm / "calibrate.xdl").read_text()
    (work / "calibrate.xdl").write_text(source)
    versions, req, first = compare(run, work, "calibrate", METERS, meters, engine, exports)
    errors = rejected(run, req, first, faults(source))
    starter = (HERE / "edit" / arm / "window.xdl").read_text()
    (work / "window.xdl").write_text(starter)
    original, _, _ = compare(run, work, "window", WINDOWS,
                              lambda *args: window(*args, corrected=False), engine, False)
    req = dict(version=1, top="window.xdl", sim="public.jsonl", engine=engine)
    (work / req["sim"]).write_bytes((HERE / "edit" / req["sim"]).read_bytes())
    rejected_start, = session(run, [req], 1)
    diag = rejected_start["diagnostic"]
    event = diag["event"]
    equal((diag["code"], event["index"], event["signal"], event["expected"], event["actual"]),
          ("E_MISMATCH", 2, "pair_u", 16, 2), "public starter")
    return dict(meters=versions, errors=errors, starter=original)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--static-orc", action="store_true")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    output = {}
    for arm in (["explicit"] if args.baseline else ["explicit", "generic"]):
        with TemporaryDirectory() as directory:
            output[arm] = check(Path(directory), args.compiler.resolve(strict=True), arm,
                                args.static_orc, not args.simulation_only)
    print(json.dumps(output, indent=2, sort_keys=True))
