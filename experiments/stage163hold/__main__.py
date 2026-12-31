"""Compare native fault reports to the frozen transition oracle, in read-only projects."""
from argparse import ArgumentParser
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import json

from experiments.stage96.runner import equal
from experiments.stage134properties.isolated import sandbox
from .oracle import FIRST, HERE, SOURCES, TESTS, observations, text, variants

COMMON = ["mutants", "pending.xum", "--lib", "flag_bank.xum", "--plan"]
BASE = [*COMMON, "plan.json"]


def witness(work, run, key, name, files, record):
    width, stimuli = TESTS[key]
    index, expected, actual = FIRST[name][key]
    event = record["first"]
    equal((event["index"], event["phase"], event["signal"], event["expected"], event["actual"]),
          (index, "after", "flags", expected, actual), (key, name))
    reduced = record["reduced"]
    indices = reduced["indices"]
    equal(indices[-1], index, (key, name))
    rows = list(observations(width, [stimuli[i - 1] for i in indices]))
    equal(reduced["rows"], rows, (key, name))
    # Rebuild the actual bad circuit, not the reference with cached outputs.
    for path, source in files.items():
        (work / "bad" / path).write_text(source)
    (work / "small.jsonl").write_text(text(rows))
    request = dict(version=1, top="bad/pending.xum", libs=["bad/flag_bank.xum"],
                   sim="small.jsonl", params={"W": width})
    reply = json.loads(run("--session-v1", codes=(1,), data=json.dumps(request) + "\n"))
    equal(reply["diagnostic"]["event"], reduced["first"], (key, name, "short replay"))
    equal(reduced["first"], dict(event, index=len(rows)), (key, name, "same fault"))
    print(key, name, index, "->", indices)


def audit(work, run):
    report = json.loads(run(*BASE, codes=(1,)))
    equal(report["format"], "xumi-mutants-v1", "format")
    equal(set(report["detected"]), {"hold", "reset", "reroute", "duplicate"}, "public")
    equal(set(report["missed"]), {"priority", "whole_word"}, "blind spots")
    equal(set(report["unresolved"]), {"commute", "bit_four"}, "no evidence")
    designs = dict(variants())
    equal(set(report["mutants"]), set(designs) - {"original"}, "inventory")
    for name, files in designs.items():
        item = report["reference"] if name == "original" else report["mutants"][name]
        failures = FIRST.get(name, {})
        catches = {"reroute": ["@wiring"], "duplicate": ["@budget"]}
        equal(item["detected_by"], catches.get(name, ["short"] if "short" in failures else []), name)
        equal(item["exposed_by"], ["separate"] if "separate" in failures else [], name)
        equal(item["budget"]["metrics"]["register_bits"], 6 if name == "duplicate" else 3, name)
        for section, key in (("tests", "short"), ("probes", "separate")):
            record = item[section][key]
            if key in failures:
                witness(work, run, key, name, files, record)
            else:
                equal(record["status"], "passed", (key, name))
    wide = json.loads(run(*COMMON, "wide.json", "-P", "W=5"))
    equal(wide["detected"], ["bit_four"], "W=5")
    witness(work, run, "wide", "bit_four", designs["bit_four"],
            wide["mutants"]["bit_four"]["tests"]["wide"])

    # Promote the probe and add nondefault parameters, without removing the
    # equivalent control to inflate the result or claim a clean proof.
    plan = json.loads((work / "plan.json").read_text())
    plan["tests"].extend(plan.pop("probes"))
    plan["tests"].append(dict(name="wide", sim="wide.jsonl", params={"W": 5}))
    (work / "all.json").write_text(json.dumps(plan))
    complete = json.loads(run(*COMMON, "all.json", codes=(3,)))
    equal(set(complete["detected"]), set(designs) - {"original", "commute"}, "all tests")
    equal(complete["missed"], [], "remaining blind spots")
    equal(complete["unresolved"], ["commute"], "no sampling proof")
    equal(complete["mutants"]["commute"]["status"], "unknown", "correct control")
    return report


def replay(work, run, report):
    path = work / "report.json"
    path.write_text(json.dumps(report))
    cmd = [*BASE, "--replay", path.name]
    changed = work / "separate.jsonl"
    original = changed.read_text()
    changed.write_text(original.replace('"spare":2', '"spare":3', 1))
    stale = json.loads(run(*cmd, codes=(2,)))
    equal(stale["error"].startswith("E_STALE"), True, "probe changed")
    changed.write_text(original)
    result = json.loads(run(*cmd))
    equal((result["status"], result["witnessed_mutants"], result["solver_invoked"]),
          ("reproduced", 6, False), "recovered")


def check(compiler, solver):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in (*SOURCES, "plan.json", "wide.json", "wiring.json", *(k+".jsonl" for k in TESTS)):
            copyfile(HERE / name, work / name)
        (work / "prefixes").mkdir()
        (work / "bad").mkdir()
        run = sandbox(work, compiler)
        replay(work, run, audit(work, run))
        if solver:
            solve = sandbox(work, compiler, solver=solver)
            report = json.loads(solve(*BASE, "--yosys", "/usr/bin/yosys", "--depth", "6", codes=(1,)))
            for name, item in report["mutants"].items():
                fault = name in FIRST and name != "bit_four"
                equal(item["sat"]["status"], "counterexample" if fault else "bounded", name)
            replay(work, run, report)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--yosys", type=Path)
    args = parser.parse_args()
    check(args.compiler.resolve(strict=True), args.yosys and args.yosys.resolve(strict=True))
