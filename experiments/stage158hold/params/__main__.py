"""Validate configurable sample histories, including unsaved edits and rollbacks."""
import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage78lang import require
from experiments.stage92.mask.clients import edit
from experiments.stage96.runner import EMIT, equal
from experiments.stage107.__main__ import expected, write_rows
from experiments.stage124.hold.checks import hardware, registers
from experiments.stage140mathhold.__main__ import session
from experiments.stage141events.__main__ import sandbox
from .oracle import BASE, EDITED, HERE, PUBLIC, parameters, ports, samples, state


def check_equal(hot, cold):
    for field in ("ok", "trace", "artifacts", "diagnostic"):
        require(hot.get(field) == cold.get(field), field)


def check_errors(run, arm, req, good, source):
    def overlay(old, new):
        return dict(req, overlays={"/case/scope.xum": edit(source, old, new)})

    errors = {"width": dict(req, params={"W": 0}),
              "missed_clear": overlay("clear = clear, take = take, x = cal",
                                      "clear = 0, take = take, x = cal")}
    if arm == "typed":
        errors["wrong_mode"] = overlay("DELTA = false]", "DELTA = true]")
        errors.update({
            "numeric_switch": dict(req, params={"DELTA": 1}),
            "bool_count": dict(req, params={"N": False}),
            "zero_width": overlay("probe: uint[W]", "probe: uint[N]"),
            "child_switch": overlay("DELTA = DELTA", "DELTA = N"),
            "child_count": overlay("N = N", "N = DELTA"),
            "bool_pin": overlay("clear = clear, take = take, x = probe",
                                "clear = DELTA, take = take, x = probe"),
        })
    else:
        errors["wrong_mode"] = overlay("TYPE_CODE = 1]", "TYPE_CODE = 2]")
        errors.update({"count": dict(req, params={"LAG_CODE": 0}),
                       "switch": dict(req, params={"TYPE_CODE": 3})})
    report = {}
    for key, bad in errors.items():
        first, wrong, restored = session(run, [req, bad, req], 1)
        fresh, = session(run, [bad], 1)
        check_equal(first, good)
        check_equal(restored, good)
        check_equal(wrong, fresh)
        diag = wrong["diagnostic"]
        if key == "wrong_mode":
            equal(diag["code"], "E_MISMATCH", key)
            event = diag["event"]
            equal((event["index"], event["phase"], event["signal"], event["expected"], event["actual"]),
                  (3, "after", "reference", 6, 2), key)
        elif key == "missed_clear":
            equal(diag["code"], "E_MISMATCH", key)
            event = diag["event"]
            equal((event["index"], event["phase"], event["signal"], event["expected"]),
                  (11, "after", "reference", 0), key)
            equal(event["actual"], 19, key)
        else:
            codes = {"switch": "E_CONSTRAINT", "bool_pin": "E_TYPE", "zero_width": "E_RANGE"}
            equal(diag["code"], codes.get(key, "E_PARAM"), key)
            equal(diag["primary"]["file"], "trail.xum" if key.startswith("child_") else "scope.xum", key)
            require(not wrong.get("trace"), diag)
            require(not wrong.get("artifacts"), diag)
        report[key] = diag
    return report


def check_config(run, work, exe, req, result, config, engine, mapped):
    require(result["ok"], result.get("diagnostic"))
    cold, = session(run, [req])
    check_equal(result, cold)
    rows = list(samples(*config))
    ideal = expected(rows)
    ideal[-1]["engine"] = engine
    require(result["trace"] == ideal, config)
    signals = ports(*config)
    inputs, outputs = signals
    artifacts = result["artifacts"]
    signature = artifacts["signature"]
    equal(registers(artifacts), state(*config), config)
    for group, pins in [("inputs", {"clk": 1, **inputs}), ("outputs", outputs)]:
        equal({name: p["width"] for name, p in signature[group].items()}, pins, config)
    actual = signature["parameters"]
    equal(actual, req["params"], config)
    # Python 1 == True, so parameter kinds and JSON value types both matter.
    for key, value in req["params"].items():
        equal(type(actual[key]), type(value), key)
    if "DELTA" in actual:
        domains = {"W": "pos", "N": "nat", "DELTA": "bool"}
        if "REF_W" in actual:
            domains.update(REF_W="pos", OFFSET="nat", REF_DELTA="bool")
        equal(signature["parameter_types"], domains, config)
    bits = sum(state(*config).values())
    report = dict(config=config, parameters=actual, state_bits=bits,
                  rebuilt=result["rebuilt"], reused=result["reused"])
    # CLI spells Boolean arguments in lower case. V1 uses JSON booleans.
    if mapped:
        cli = dict(req, params={k: str(v).lower() for k, v in req["params"].items()})
        report["hardware"] = hardware(work, exe, cli, inputs, outputs, rows, bits)
    return report


def trial(exe, arm, top_file, engine, mapped):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        source = top_file.read_text()
        (work / "tap.xum").write_bytes((HERE / "tap.xum").read_bytes())
        (work / "trail.xum").write_bytes((HERE / arm / "trail.xum").read_bytes())
        (work / "scope.xum").write_text(source)
        prefix = sandbox(exe, work)

        def run(*args, data, status):
            p = subprocess.run([*prefix, *args], input=data, capture_output=True, timeout=90)
            require(p.returncode == status and not p.stderr, (p.returncode, p.stderr[:600], p.stdout[-700:]))
            return p.stdout

        reference = HERE / arm / "scope.xum"
        configs = BASE if top_file == reference else EDITED
        requests = []
        for i, cfg in enumerate(configs):
            vector = f"{i}.jsonl"
            write_rows(work, samples(*cfg), vector)
            requests.append(dict(version=1, top="scope.xum", libs=["trail.xum", "tap.xum"],
                                 params=parameters(arm, *cfg), sim=vector, engine=engine, emit=EMIT))

        first = requests[0]
        replies = session(run, [*requests, first, first, dict(first, params={})])
        for undo in replies[-3:]:
            check_equal(undo, replies[0])
        require(not replies[-2]["rebuilt"] and replies[-2]["plan_reused"], arm)
        report = {"results": [check_config(run, work, exe, req, result, cfg, engine, mapped)
                              for req, result, cfg in zip(requests, replies[:-3], configs, strict=True)]}
        if configs == BASE:
            report["faults"] = check_errors(run, arm, first, replies[0], source)
        else:
            # Leaving REF_W out must track the new W, not the original default.
            default = dict(first, params={"W": 3}, sim="narrow.jsonl")
            narrow = list(samples(3, 0, False, 3, 0, False))
            write_rows(work, narrow, default["sim"])
            bad = {"REF_DELTA": 1} if arm == "typed" else {"REF_TYPE": 3}
            left, wrong, right = session(run, [default, dict(default, params=bad), default], 1)
            check_equal(left, right)
            equal(wrong["diagnostic"]["code"], "E_PARAM" if arm == "typed" else "E_CONSTRAINT", arm)
            equal(left["artifacts"]["signature"]["parameters"]["REF_W"], 3, arm)
            ideal = expected(narrow)
            ideal[-1]["engine"] = engine
            require(left["trace"] == ideal, arm)
            # Compare the answer as an unsaved draft, then withdraw it and
            # require the exact original observations, paths and outputs.
            (work / "scope.xum").write_text(reference.read_text())
            write_rows(work, samples(*BASE[0]), "before.jsonl")
            original = dict(first, params={}, sim="before.jsonl")
            changed = dict(first, overlays={"/case/scope.xum": source})
            before, after, undo = session(run, [original, changed, original])
            require(before["ok"], before)
            check_equal(before, undo)
            check_equal(after, replies[0])
            broken, = session(run, [dict(first, params={})], 1)
            event = broken["diagnostic"]["event"]
            equal((event["index"], event["signal"], event["expected"], event["actual"]),
                  (1, "reference", 13, 0), "old monitor")
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--engine", choices=["interpreter", "orc"], default="interpreter")
    parser.add_argument("--simulation-only", action="store_true")
    args = parser.parse_args()
    for n, config in enumerate(PUBLIC):
        public = (HERE / f"public{n}.jsonl").read_text().splitlines()
        equal(list(map(json.loads, public)), list(samples(*config, public=True)), n)
    data = {}
    for arm in (["explicit"] if args.baseline else ["explicit", "typed"]):
        cases = {"base": HERE / arm / "scope.xum"}
        if args.baseline:
            cases["reference"] = HERE / "solution" / arm / "scope.xum"
        else:
            folder = submitted(HERE / "answers") / arm
            record = json.loads((folder.parent / "attempts.json").read_text())[arm]
            require(record["start"] < record["saved1"] < record["end1"] < record["start"] + 900_000_000_000,
                    record)
            equal(record["exit1"], 0, arm)
            outputs = [json.loads(line) for line in (folder / "out1").read_text().splitlines()]
            equal(outputs, [item for cfg in PUBLIC for item in expected(list(samples(*cfg, public=True)))], arm)
            cases["answer"] = folder / "draft1.xum"
            if arm == "typed":
                equal(cases["answer"].read_bytes(), (HERE / "solution/typed/scope.xum").read_bytes(), "project source")
        data[arm] = {name: trial(args.compiler.resolve(strict=True), arm, path, args.engine,
                                 not args.simulation_only) for name, path in cases.items()}
    if not args.baseline:
        for name in ("base", "answer"):
            pairs = zip(*(data[arm][name]["results"] for arm in ("explicit", "typed")), strict=True)
            for original, candidate in pairs:
                for key in ("config", "state_bits", "hardware"):
                    equal(original.get(key), candidate.get(key), key)
    print(json.dumps(data, indent=2))
