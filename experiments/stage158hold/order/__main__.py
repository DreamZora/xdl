"""Check admitted readings and gauge changes without using DUT-generated expectations."""
import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage96.runner import EMIT, equal
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage124.hold.checks import hardware, registers
from experiments.stage140mathhold.__main__ import session
from experiments.stage141events.__main__ import sandbox
from .oracle import CONFIGS, rows

HERE = Path(__file__).resolve().parent
TOP = "sensor.xdl"
LEAF = "separation.xdl"


def reference(source, arm):
    addition = """        inst panel = separation[W = W](observation = best, reference = bound)
        if MODE == 1 {
            let display = panel.distance
        } else {
            let display = panel.rise
        }
"""
    prefix = "        next last =" if arm == "explicit" else "        drive gauge ="
    inserted = edit(source, prefix, addition + prefix)
    return edit(inserted, "drive gauge = best", "drive gauge = display")


def faults(source, candidate):
    changes = {
        "double_update": ("next best = clear", "next best = 0\n        next best = clear", "E_DUP"),
        "double_driver": ("drive peak = best", "drive peak = best\n        drive peak = 0", "E_DUP"),
        "loop": ("observation = sample", "observation = measure.distance", "E_COMB_LOOP"),
        "scope": ("drive gauge = best", "drive gauge = i", "E_NAME"),
        "wrong_mode": ("if MODE == 1", "if MODE == 2", (4, 63, 32)),
        "missed_clear": ("next best = clear", "next best = clear & take", (6, 0, 63)),
        "new_instead_of_old": ("reference = last", "reference = sample", (2, 31, 0)),
    }
    if candidate:
        changes["forward"] = ("drive peak = best", "drive peak = later\n        let later = best", "E_NAME")
    for name, (old, new, want) in changes.items():
        yield name, edit(source, old, new), want


def same(left, right):
    for key in ("ok", "artifacts", "trace", "diagnostic"):
        require(left.get(key) == right.get(key), key)


def reject(run, req, good, variants):
    report = {}
    for name, source, want in variants:
        bad = dict(req, overlays={"/case/sensor.xdl": source})
        first, wrong, restored = session(run, [req, bad, req], 1)
        cold, = session(run, [bad], 1)
        same(first, good)
        same(wrong, cold)
        same(restored, good)
        diag = wrong["diagnostic"]
        equal(diag["primary"]["file"], TOP, name)
        result = dict(code=diag["code"], line=diag["primary"]["line"])
        if isinstance(want, tuple):
            equal(diag["code"], "E_MISMATCH", name)
            witness = {k: diag["event"][k] for k in ("index", "expected", "actual", "phase", "signal")}
            equal(tuple(witness.values()), (*want, "after", "peak"), name)
            result.update(witness)
        else:
            equal(diag["code"], want, name)
            require(not wrong.get("trace") and not wrong.get("artifacts"), name)
        report[name] = result
    return report


def evaluate(work, run, args, source, upgraded, exports):
    (work / TOP).write_text(source)
    trace = []
    requests = []
    for w, mode in CONFIGS:
        path = f"w{w}-mode{mode}.jsonl"
        trace.append(list(rows(w, mode, upgraded)))
        write_rows(work, trace[-1], path)
        requests.append(dict(version=1, top=TOP, libs=[LEAF], emit=EMIT, engine=args.engine,
                             sim=path, params=dict(W=w, MODE=mode)))
    replies = session(run, [*requests, requests[0], requests[0]])
    for reply in replies[-2:]:
        same(reply, replies[0])
    require(replies[-1]["plan_reused"] and not replies[-1]["rebuilt"], "unchanged after undo")
    report = []
    for req, steps, result in zip(requests, trace, replies[:-2], strict=True):
        fresh, = session(run, [req])
        same(result, fresh)
        golden = expected(steps)
        golden[-1]["engine"] = args.engine
        require(result["ok"] and result["trace"] == golden, req)
        paths = {"sensor", "sensor.measure"}
        if upgraded:
            paths.add("sensor.panel")
        equal(set(result["artifacts"]["netmap"]["paths"]), paths, req)
        w = req["params"]["W"]
        equal(registers(result["artifacts"]), {"sensor.last": w, "sensor.best": w}, req)
        item = dict(params=req["params"], samples=len(steps))
        if exports:
            inputs = dict(rst=1, clear=1, take=1, sample=w, bound=w)
            outputs = dict(reading=w, peak=w, alarm=1, odd=1, gauge=w)
            item["cost"] = hardware(work, args.compiler, req, inputs, outputs, steps, 2*w)["costs"]
        report.append(item)
    return report, requests[0], replies[0]


def isolated_run(compiler, work):
    cmd = sandbox(compiler, work)

    def run(*flags, data, status):
        result = subprocess.run([*cmd, *flags], input=data, capture_output=True, timeout=90)
        require(result.returncode == status and not result.stderr, (result.stderr, result.stdout[-500:]))
        return result.stdout

    return run


def check(work, args, arm):
    run = isolated_run(args.compiler, work)
    (work / LEAF).write_bytes((HERE / LEAF).read_bytes())
    src = (HERE / arm / TOP).read_text()
    measurements, req, good = evaluate(work, run, args, src, False, not args.simulation_only)
    report = dict(design=measurements)
    cases = list(faults(src, not args.baseline))
    if args.baseline:
        cases.append(("old_order", (HERE / "interleaved" / TOP).read_text(), "E_SYNTAX"))
    report["faults"] = reject(run, req, good, cases)
    public = [json.loads(line) for line in (HERE / "edit/public.jsonl").read_text().splitlines()]
    equal(public, list(rows(*CONFIGS[0], True))[:7], "public vectors")
    write_rows(work, public, "public.jsonl")
    start, = session(run, [dict(req, sim="public.jsonl")], 1)
    event = start["diagnostic"]["event"]
    equal((event["index"], event["signal"], event["expected"], event["actual"]),
          (1, "gauge", 63, 0), "old gauge")
    ref = reference(src, arm)
    report["reference"] = evaluate(work, run, args, ref, True, False)[0]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--engine", choices=["interpreter", "orc"], default="interpreter")
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    args.compiler = args.compiler.resolve(strict=True)
    report = {}
    for arm in ["explicit"] if args.baseline else ["explicit", "interleaved"]:
        with TemporaryDirectory() as folder:
            report[arm] = check(Path(folder), args, arm)
    if not args.baseline:
        equal(report["explicit"]["design"], report["interleaved"]["design"], "placement cost")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
