"""Check the stage 25 circuits, or replay the witnesses and seeds of an existing report."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

from xumi_tools.verify.formal import CHECKS, READ, interface, run, verify
from xumi_tools.verify.trials import score, simulate, stimulus
from ..legacy_release import ROOT as V1
from ..stage13 import MASK_BEFORE
from .models import CASES


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SEEDS = [2501, 2502, 2503]
FORMAT = "xumi-stage25-v1"


def require(test, context):
    if not test:
        raise RuntimeError(str(context))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def replace_once(source, original, change):
    require(source.count(original) == 1, f"expected one occurrence: {original}")
    return source.replace(original, change)


def configure(work, compiler, case, logical, mutant):
    """Use unchanged dependencies and mutate only the copied top module."""
    source = work / case.source
    source.parent.mkdir(exist_ok=True, parents=True)
    text = (ROOT / case.source).read_text()
    if mutant:
        text = replace_once(text, case.original, case.mutation)
    command = [compiler, source]
    if logical:
        text = replace_once(text, 'import Alerts from "alerts.xdl"', 'import platform.alerts as Alerts')
    source.write_text(text)
    if logical:
        result = subprocess.run([*command, "--emit", "signature"],
                                text=True, capture_output=True, timeout=30)
        require(result.returncode > 0 and "E_IMPORT" in result.stderr
                and "unbound library platform.alerts" in result.stderr, result)
        command.extend(["--library", f"platform.alerts={source.with_name('alerts.xdl')}"])
    graph = json.loads(run([*command, "--emit", "sources"]))
    if logical:
        binding, = graph["bindings"]
        require(binding["key"] == "platform.alerts" and binding["local"] == "Alerts"
                and Path(binding["path"]) == source.with_name("alerts.xdl"), binding)
    files = {}
    for item in graph["files"]:
        path = Path(item["path"])
        require(digest(path) == item["sha256"], item)
        files[str(path.relative_to(work))] = item["sha256"]
    require(case.source in files, files)
    return command, files


def evaluate(top, case, frames):
    return score(top, frames, case.reference, case.monitor, case.events)


def check_formal(command, top, spec, target, case, mutant, saved=None):
    report = verify(command, spec, target=target) if saved is None else saved
    success = "bounded" if top.clock else "proved"
    expected = "counterexample" if mutant else success
    require((report["module"], report["target"], report["status"], report["reset"])
            == (top.name, target, expected, top.reset), report)
    require((report["first"], report["last"]) == ((2, 8) if top.clock else (1, 1)), report)
    require(report["checks"].keys() == CHECKS.keys(), report)
    for name, item in report["checks"].items():
        status = "reached" if name == "activation" else expected
        require(item["status"] == status, (name, report))
        if status == success:
            require(item == dict(status=success), item)
            continue
        inputs = item["inputs"]
        require(report["first"] <= item["step"] == len(inputs) <= report["last"], item)
        replay = evaluate(top, case, simulate(command, top, inputs))
        first = replay["first"]
        require(name in first and first[name]["step"] == item["step"], (name, item, first))
        if not mutant:
            require("difference" not in first and "assertion" not in first, first)
        if saved is not None:
            require(item["replay"] == first, item)
        else:
            item["replay"] = first
    return report


def random_trials(command, top, case, seed, mutant):
    count = 4096 if top.name == "Adder" else 512
    inputs = stimulus(top, seed, count)
    frames = simulate(command, top, inputs)
    report = evaluate(top, case, frames)
    report.update(seed=seed, samples=count, inputs_sha256=sha256(
        json.dumps(inputs, separators=(",", ":"), sort_keys=True).encode()).hexdigest())
    if count > 512:
        require(inputs[:512] == stimulus(top, seed, 512), seed)
        report["initial_512"] = evaluate(top, case, frames[:512])
        if not mutant:
            require(report["initial_512"]["missing"] == ["cin_causes_carry"], report)
    if mutant:
        first = report["first"]
        require(report["status"] == "failed"
                and set(first) == {"difference", "equivalence", "assertion", "activation"}, report)
        report["prefix"] = inputs[:max(item["step"] for item in first.values())]
    else:
        require(report["status"] == "sampled", report)
    return report


def controls(compiler, work):
    """A tautology under a dead antecedent cannot pass validation."""
    spec = work / "inactive.v"
    spec.write_text(replace_once((HERE / "Adder.v").read_text(),
                                 "xumi_trigger = cin;", "xumi_trigger = 1'b0;"))
    report = verify([compiler, ROOT / CASES["Adder"].source], spec)
    require(report["status"] == "uncovered"
            and report["checks"]["activation"]["status"] == "unreachable", report)
    return report


def verify_project(work, compiler, name, logical, mutant, saved):
    case = CASES[name]
    command, files = configure(work, compiler, case, logical, mutant)
    top = interface(command)
    require(top.name == name, top)
    spec = HERE / f"{name}.v"
    result = dict(files=files, spec_sha256=digest(spec))
    if logical:
        result.update(key="platform.alerts", unbound="E_IMPORT")
    formal = {}
    for target in READ:
        old = None if saved is None else saved["formal"][target]
        if saved is not None:
            require(isinstance(old, dict), target)
        formal[target] = check_formal(command, top, spec, target, case, mutant, old)
    result["formal"] = formal
    result["random"] = [random_trials(command, top, case, seed, mutant) for seed in SEEDS]
    if saved is not None:
        require(result == saved, f"report changed for {name}, logical={logical}, mutant={mutant}")
    return result


def check(args):
    compiler = args.compiler.resolve()
    baseline = args.baseline.resolve() if args.baseline else None
    saved = json.loads(args.replay.read_text()) if args.replay else None
    projects = {}
    report = dict(format=FORMAT, projects=projects, model_sha256=digest(HERE / "models.py"),
                  compiler=dict(version=run([compiler, "--version"]).strip(), sha256=digest(compiler)),
                  python=platform.python_version())
    if args.replay:
        require(isinstance(saved, dict) and saved["format"] == FORMAT
                and saved["model_sha256"] == report["model_sha256"], "incompatible report")
    if baseline:
        require(not baseline.samefile(compiler), "expected distinct compiler paths")
        report["baseline"] = dict(version=run([baseline, "--version"]).strip(),
                                  sha256=digest(baseline), matches=[])
    with tempfile.TemporaryDirectory(prefix="stage25-") as tmp:
        work = Path(tmp).resolve()
        for folder in ("examples/imports", "stdlib"):
            shutil.copytree(V1 / folder, work / folder)
        if saved is not None:
            mask = "stdlib/trial/XMaskMerge.xdl"
            # A relocated witness still binds the exact source used by its proof.
            recorded = saved["projects"]["AlarmPanel"]["original"]["files"][mask]
            if recorded == digest(MASK_BEFORE):
                shutil.copyfile(MASK_BEFORE, work / mask)
            require(recorded == digest(work / mask), "unrecognized XMaskMerge snapshot")
        if not args.replay:
            report["yosys"] = dict(version=run(["yosys", "-V"]).strip(),
                                   sha256=digest(Path(shutil.which("yosys"))))
            report["inactive"] = controls(compiler, work)
        for name in CASES:
            for logical in ([False, True] if name == "AlarmPanel" else [False]):
                key = name + (".logical" if logical else "")
                projects[key] = {}
                for variant in ("original", "mutant"):
                    mutant = variant == "mutant"
                    old = None if saved is None else saved["projects"][key][variant]
                    if args.replay:
                        require(isinstance(old, dict), key)
                    if baseline and not logical:
                        original = verify_project(work, baseline, name, False, mutant, None)
                    result = verify_project(work, compiler, name, logical, mutant, old)
                    if baseline and not logical:
                        require(original == result, f"changed baseline evidence for {key}/{variant}")
                        report["baseline"]["matches"].append([key, variant])
                    projects[key][variant] = result
                    if logical:
                        path = projects[name][variant]
                        for mode in ["formal", "random"]:
                            require(result[mode] == path[mode], (key, mode))
                        top = CASES[name].source
                        require(result["files"][top] != path["files"][top], top)
                        require({**result["files"], top: None} == {**path["files"], top: None},
                                "transitive library inputs changed")
    if args.replay:
        require(projects == saved["projects"], "project inventory changed")
    for key, executable in [("compiler", compiler), ("baseline", baseline)]:
        if executable:
            require(digest(executable) == report[key]["sha256"], f"{key} changed during the test")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--baseline", type=Path, help="also check all original path-based cases")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", type=Path, help="save formal witnesses and random seeds")
    mode.add_argument("--replay", type=Path, help="interpreter replay only, no new SAT checks")
    args = parser.parse_args()
    if args.replay and args.baseline:
        parser.error("--replay cannot run new baseline proofs")
    result = check(args)
    if args.json:
        args.json.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    cases = [case for variants in result["projects"].values() for case in variants.values()]
    builds = [proof for case in cases for proof in case["formal"].values()]
    witnesses = [item for proof in builds for item in proof["checks"].values() if "inputs" in item]
    trials = [trial for case in cases for trial in case["random"]]
    print(json.dumps(dict(mode="replay" if args.replay else "sat_and_replay",
                          projects=len(cases), sat_builds=0 if args.replay else len(builds),
                          baseline_builds=len(result.get("baseline", {}).get("matches", [])) * len(READ),
                          witnesses=len(witnesses), trials=len(trials),
                          samples=sum(trial["samples"] for trial in trials))))


if __name__ == "__main__":
    main()
