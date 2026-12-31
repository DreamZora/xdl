"""Compare unsigned vs. signed calibrations and verify independently repaired windows."""
import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage96.runner import EMIT, equal
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage125hold.__main__ import changes
from experiments.stage140mathhold.__main__ import hardware, session
from experiments.stage141events.__main__ import sandbox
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
        reqs.append(dict(version=1, top=f"{top}.xum", params=params, engine=engine,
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


def faults(source, arm):
    cases = {
        "lost_sign": (edit(source, "out pressure: sint[S]", "out pressure: uint[S]"), "E_TYPE"),
        "short": (edit(source, "out flow_low: uint[W]", "out flow_low: uint[W - 1]"), "E_TYPE"),
        "inverted": (edit(source, "bit_at(active, i)", "!bit_at(active, i)"), "E_MISMATCH"),
    }

    if arm == "generic":
        cases.update({
            "ambiguous": (edit(source, "d.reading, d.factor", "d.reading, 1"), "E_PARAM"),
            "mixed": (edit(source, "d.reading, d.factor", "d.reading, as_sint(d.factor)"), "E_TYPE"),
            "map_width": (edit(source, "Flow[N]: uint[P]", "Flow[N]: uint[P - 1]"), "E_TYPE"),
            "reduce_width": (edit(source, "sum_u[N], add", "sum_u[N], product"), "E_TYPE"),
        })
    return cases


def disambiguate(run, work, req, good, source):
    label = "product(d.reading, d.factor)"
    explicit = edit(source, label, "product[A = uint[W], B = uint[G]](d.reading, d.factor)")
    fixed = edit(source, label, "product[B = uint[G]](d.reading, 1)")
    # Gain one on each unsigned lane leaves its raw reading intact. The signed
    # path must still use the live input, including gains with their sign set.
    rows = meters()[2]
    for row in rows:
        pins = row["inputs"]
        samples = [(pins["raw"] >> (5*i)) & 31 for i in range(3)]
        amount = sum(x for i, x in enumerate(samples) if (pins["active"] >> i) & 1)
        row["expect"].update(flow=int.from_bytes(bytes(samples), "little"),
                             total=amount, flow_low=amount % 32)
    write_rows(work, rows, "unity.jsonl")
    request = dict(req, overlays={"/case/calibrate.xum": explicit})
    repair = dict(req, overlays={"/case/calibrate.xum": fixed}, sim="unity.jsonl")
    every, partial, restored = session(run, [request, repair, req])
    require(every["ok"] and every["trace"] == good["trace"], "explicit specialization")
    ref = expected(rows)
    ref[-1]["engine"] = req["engine"]
    require(partial["ok"] and partial["trace"] == ref, "partial specialization")
    same(good, restored)


def rejected(run, req, good, changes):
    result = {}
    for name, (text, code) in changes.items():
        bad = dict(req, overlays={f"/case/{req['top']}": text})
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
        location = {"ambiguous": "product", "mixed": "product",
                    "map_width": "flow_product", "reduce_width": "product"}
        if name in location:
            equal(token, location[name], name)
        if name == "ambiguous":
            require("product.B" in diag["message"], diag)
        if code == "E_MISMATCH":
            event = diag["event"]
            witness = {k: event[k] for k in ("index", "phase", "signal", "expected", "actual")}
            equal(witness, dict(index=1, phase="after", signal="total", expected=651, actual=0), name)
            result[name]["event"] = witness
        else:
            require(token and not wrong.get("trace") and not wrong.get("artifacts"), name)
    return result


def answer(work, run, arm, engine, exports, starter, public_request):
    folder = submitted(HERE / "answers") / arm
    elapsed = int((folder / "end").read_text()) - int((folder / "start").read_text())
    require(0 < elapsed <= 900_000_000_000, elapsed)
    source = (folder / "window.xum").read_text()
    equal(source.partition("{")[0], starter.partition("{")[0], "port signature")
    for spelling in ("type(int)", "array_map(", "array_reduce("):
        equal(source.count(spelling), starter.count(spelling), spelling)
    saved = [json.loads(row) for row in (folder / "public.log").read_text().splitlines()]
    equal(saved, expected(window(public=True)[2]), "saved draft")
    changed = dict(public_request, overlays={"/case/window.xum": source})
    before, after = session(run, [public_request, changed], 1)
    equal(before["diagnostic"]["code"], "E_MISMATCH", "old behavior")
    public_trace = expected(window(public=True)[2])
    public_trace[-1]["engine"] = engine
    equal(after["trace"], public_trace, "published answer")
    (work / "window.xum").write_text(source)
    reports, req, good = compare(run, work, "window", WINDOWS, window, engine, exports)
    unsigned = edit(source, "out total_s: sint[S]", "out total_s: uint[S]")
    fault = rejected(run, req, good, {"wrong_sign": (unsigned, "E_TYPE")})
    return dict(elapsed_ns=elapsed, measurements=reports, faults=fault,
                changes=changes(HERE / "edit" / arm, folder))


def check(work, exe, arm, engine, exports, baseline):
    cmd = sandbox(exe, work)

    def run(*args, data, status):
        proc = subprocess.run([*cmd, *args], input=data, capture_output=True, timeout=90)
        require(proc.returncode == status and not proc.stderr, (proc.returncode, proc.stderr[:500]))
        return proc.stdout

    source = (HERE / arm / "calibrate.xum").read_text()
    (work / "calibrate.xum").write_text(source)
    versions, req, first = compare(run, work, "calibrate", METERS, meters, engine, exports)
    errors = rejected(run, req, first, faults(source, arm))
    if arm == "generic":
        disambiguate(run, work, req, first, source)
    starter = (HERE / "edit" / arm / "window.xum").read_text()
    (work / "window.xum").write_text(starter)
    original, _, _ = compare(run, work, "window", WINDOWS,
                              lambda *args: window(*args, corrected=False), engine, False)
    req = dict(version=1, top="window.xum", sim="public.jsonl", engine=engine)
    (work / req["sim"]).write_bytes((HERE / "edit" / req["sim"]).read_bytes())
    rejected_start, = session(run, [req], 1)
    diag = rejected_start["diagnostic"]
    event = diag["event"]
    equal((diag["code"], event["index"], event["signal"], event["expected"], event["actual"]),
          ("E_MISMATCH", 2, "pair_u", 16, 2), "public starter")
    result = dict(meters=versions, errors=errors, starter=original)
    if not baseline:
        result["answer"] = answer(work, run, arm, engine, exports, starter, req)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--engine", choices=["interpreter", "orc"], default="interpreter")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    output = {}
    for arm in (["explicit"] if args.baseline else ["explicit", "generic"]):
        with TemporaryDirectory() as directory:
            output[arm] = check(Path(directory), args.compiler.resolve(strict=True), arm,
                                args.engine, not args.simulation_only, args.baseline)
    print(json.dumps(output, indent=2, sort_keys=True))
