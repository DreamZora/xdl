"""Replay the frozen station, charging edits, and reversible faults."""
from experiments.holdout import submitted
import argparse
import json
from pathlib import Path
import re
from subprocess import PIPE, Popen
from tempfile import TemporaryDirectory

from experiments.constant_math.hold.checks import trace
from experiments.constant_math.hold.hardware import FORMATS, hardware
from experiments.stage13.hardware import logic
from experiments.stage39c import require
from experiments.stage125hold.__main__ import changes
from .oracle import workload

HERE = Path(__file__).resolve().parent
TRIAL = HERE.parent / "stage126/lib"
STD = HERE.parents[1] / "stdlib"
PIPELINE = [HERE.parent / "stage116/pipeline.xum", HERE.parent / "stage96/slot.xum"]


def faults(name, typed, work):
    if name == "upgrade":
        yield "threshold", "charge.xum", ">= 33", ">= 32", (117, "after", "alert", 0, 1)
    if name != "observatory":
        return
    top = "observatory.xum"
    if typed:
        yield ("order", "timestamp.xum", "orbit: uint[7], phase: uint[2]",
               "phase: uint[2], orbit: uint[7]", None)
    else:
        yield ("order", top, "cat(z.data_out, arb.data_out)",
               "cat(cat(slice(z.data_out, 1, 0), slice(z.data_out, 8, 2)), arb.data_out)",
               (6, "after", "archive_data", 1445297, 363953))
    # Exchange the complete endpoint, including its backward ready path.
    body = (work/top).read_text().split("sync rising(clk)")[1]
    swap = {"alpha": "beta", "beta": "alpha"}
    exchanged = re.sub(r"\b(alpha|beta)\b", lambda m: swap[m.group()], body)
    yield "source", top, body, exchanged, (2, "after", "alpha_ready", 1, 0)
    yield ("pause", top, "stop = stop", "stop = cat(bit_at(stop, 0), bit_at(stop, 1))",
           (16, "before", "alpha_ready", 1, 0))


def inspect(case, artifacts, typed):
    definitions = artifacts["ir"]["definitions"]
    top = definitions[case.top]
    sig = top["signature"]
    for direction, expected in (("inputs", {"clk": 1, **case.inputs}), ("outputs", case.outputs)):
        actual = {k: v["width"] for k, v in sig[direction].items()}
        require(actual == expected, (direction, actual))
    head = artifacts["sv"].split(f"module {case.top}(")[1].split(");")[0]
    pins = re.findall(r"(?:input|output) wire (?:\[\d+:0\] )?(\w+)", head)
    require(len(pins) == len(case.inputs) + 1 + len(case.outputs), pins)
    if typed:
        inst = top["instances"]
        require(inst["x"]["definition"] == inst["y"]["definition"], "lost slot sharing")
        if case.top == "observatory":
            require(inst["x"]["definition"] != inst["z"]["definition"], "merged Hit and Tick")
        source = "alpha_data" if case.top == "observatory" else "fast_data"
        dest = "archive_data" if case.top == "observatory" else "billing_data"
        layouts = {n: sig["inputs"][source]["layout"] for n in ("x", "y", "arb")}
        if case.top == "observatory":
            layouts["z"] = sig["inputs"]["epoch_data"]["layout"]
        layouts.update({n: sig["outputs"][dest]["layout"] for n in ("line", "waiters", "copies")})
        for name, layout in layouts.items():
            unit = definitions[inst[name]["definition"]]["signature"]
            require(layout == unit["type_parameters"]["T"], name)
            ports = unit["inputs"] | unit["outputs"]
            for pin in ports:
                if pin.endswith("_data"):
                    require(layout == ports[pin]["layout"], (name, pin))
    return pins


def session(work, exe, request, case, name, typed):
    data = json.dumps(request) + "\n"
    expected = trace(case)
    records = {}
    with Popen([exe, "--session-v1"], cwd=work, stdin=PIPE, stdout=PIPE, text=True) as proc:
        def submit(ok=True):
            proc.stdin.write(data)
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            require(reply["ok"] is ok, reply.get("diagnostic", "missed injected fault"))
            if ok:
                require(reply["trace"] == expected, "interpreter trace mismatch")
            return reply

        good = submit()
        pins = inspect(case, good["artifacts"], typed)
        notices = good.get("notices", [])
        require(all(n["code"] == "N_UNVERIFIED_PARAMS" for n in notices), notices)
        for key, file, old, new, event in faults(name, typed, work):
            path = work / file
            text = path.read_text()
            require(text.count(old) == 1, (file, key))
            path.write_text(text.replace(old, new))
            error = submit(False)["diagnostic"]
            if event:
                got = error["event"]
                fields = ("index", "phase", "signal", "expected", "actual")
                require(error["code"] == "E_MISMATCH" and tuple(got[k] for k in fields) == event, error)
                records[key] = {k: got[k] for k in fields}
            else:
                require(error["code"] == "E_TYPE" and "Tick field 1 (orbit vs phase)" in error["message"],
                        error)
                require(error["primary"]["file"] == "observatory.xum" and
                        error["secondary"]["file"] == "timestamp.xum", error)
                records[key] = error
            path.write_text(text)
            require(submit()["artifacts"] == good["artifacts"], f"stale after {key}")
        proc.stdin.close()
    require(proc.returncode == int(bool(records)), "wrong session return code")
    return dict(pins=pins, faults=records, notices=[n["module"] for n in notices])


def check(exe, work, folder, name, arm, case):
    typed = arm == "typed"
    root = TRIAL if typed else STD
    libs = [] if typed else [str(p) for p in PIPELINE]
    top = case.top + ".xum"
    for source in folder.glob("*.xum"):
        (work / source.name).write_bytes(source.read_bytes())
        if source.name != top:
            libs.append(source.name)
    request = dict(version=1, top=top, library_roots=[str(root)], libs=libs,
                   emit=["ir", *FORMATS], sim="rows.jsonl")
    (work/request["sim"]).write_text("".join(json.dumps(row)+"\n" for row in case.rows))
    result = session(work, exe, request, case, name, typed)
    args = [exe, top, "--library-root", root]
    for lib in libs:
        args.extend(["--lib", lib])
    costs = {}
    for fmt in FORMATS:
        hardware(work, args, case, fmt)
        module = json.loads((work/"mapped.json").read_text())["modules"][case.top]
        costs[fmt] = logic(module)
    return result | dict(costs=costs)


def run(exe):
    timing = json.loads((HERE/"timing.json").read_text())
    results = {}
    for name in ("observatory", "initial", "upgrade"):
        case, stats = workload(name)
        result = dict(cycles=len(case.rows), transfers=stats)
        for arm in ("bits", "typed"):
            initial = HERE / "edit" / arm
            answer = submitted(HERE / "answers") / arm / "1"
            folder = dict(observatory=HERE/"observatory"/arm, initial=initial, upgrade=answer)[name]
            with TemporaryDirectory() as tmp:
                result[arm] = check(exe, Path(tmp), folder, name, arm, case)
            if name == "upgrade":
                require(0 < timing[arm]["seconds"] <= 900, timing[arm])
                size = (HERE/"edit/TASK.md").stat().st_size + (initial/"charge.xum").stat().st_size
                result[arm].update(changes=changes(initial, answer), context_bytes=size)
        pins = result["bits"]["pins"]
        require(pins == result["typed"]["pins"], "arm pin order differs")
        if name == "upgrade":
            require(pins == results["initial"]["bits"]["pins"] + ["alert"], "edit reordered pins")
        results[name] = result
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.compiler.resolve()), indent=2, ensure_ascii=False))
