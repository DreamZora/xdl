"""Host-side checks. Only the candidate and independent .xum inputs enter bwrap."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.iteration.standalone import isolated_run
from experiments.range_checks.__main__ import COUNT_FAULT, FAULTS, edit

CODES = {"safe": 0, "intentional_wrap": 0, "counterexample": 1, "unknown": 3}


def arguments(report):
    """Recover the inputs of the archived stage-12c requests, not their outputs."""
    args = [report["site"]["signal"]]
    if report["signed"]:
        args.append("--signed")
    if report["intentional_wrap"]:
        args.append("--intentional-wrap")
    else:
        lo, hi = report["allowed"]
        args.extend(["--bits", str(report["bits"]), "--allowed", f"{lo}:{hi}"])
    if "round_even" in report:
        rounding = report["round_even"]
        args.extend(["--round-even", f"{rounding['numerator']}:{rounding['fractional_bits']}"])
    for name, source in report.get("domains", {}).items():
        if report["signed"] and not source["signed"]:
            args.extend(["--unsigned", name])
        if source["origin"] == "caller":
            lo, hi = source["span"]
            args.extend(["--assume", f"{name}={lo}:{hi}"])
    return args


def archive(compiler):
    cases = json.loads(Path("experiments/range_checks/results.json").read_text())["designs"]
    counts = Counter()
    for name, case in cases.items():
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = next(iter(case["reports"].values()))["site"]
            args = [first["file"], "--emit", "ir"]
            for key, value in first["parameters"].items():
                args.extend(["-P", f"{key}={value}"])
            for path in map(Path, case["inputs"]):
                source = path.read_text()
                mutation = COUNT_FAULT if name == "wrong_priority" else FAULTS.get(name)
                if mutation:
                    source = edit(source, *mutation[:2])
                (root / path.name).write_text(source)
                if path.name != first["file"]:
                    args.extend(["--lib", path.name])
            run = isolated_run(root, compiler)
            data = run(*args)
            for label, expected in case["reports"].items():
                status = expected["status"]
                actual = json.loads(run("ranges", "-", *arguments(expected),
                                        data=data, status=CODES[status]))
                if actual != expected:
                    raise ValueError((name, label, actual, expected))
                counts[status] += 1
    if counts != dict(safe=13, counterexample=13, intentional_wrap=2, unknown=2):
        raise ValueError(counts)
    return counts


def signed_project(compiler):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for filename in ("Control.xum", "multiply.xum"):
            shutil.copyfile(Path("experiments/stage95/signed/typed") / filename, root / filename)
        run = isolated_run(root, compiler)
        data = run("Control.xum", "--lib", "multiply.xum", "--emit", "ir")
        (root / "checked IR.json").write_bytes(data)
        for signal, limit, code, bound, losses in (
            ("wrapped", 63, 3, None, None), ("wrapped", 64, 1, [-8, 6], 16),
            ("sum", 64, 0, [-8, 6], 0), ("below", 64, 0, [0, 1], 0),
        ):
            result = json.loads(run("ranges", "checked IR.json", signal,
                                    "--limit", str(limit), status=code))
            if (result.get("bound"), result.get("overflows"), result["checked"],
                result["points"]) != (bound, losses, 0 if code == 3 else 64, 64):
                raise ValueError((signal, result))
        below = json.loads(run("ranges", "-", "below", "--assume", "value=-4:-1",
                               "--assume", "limit=0:3", data=data))
        if below["bound"] != [1, 1] or below["checked"] != 16:
            raise ValueError(below)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    candidate = parser.parse_args().compiler.resolve(strict=True)
    counts = archive(candidate)
    signed_project(candidate)
    print(json.dumps({"archive": counts, "signed_project": 5}, sort_keys=True))
