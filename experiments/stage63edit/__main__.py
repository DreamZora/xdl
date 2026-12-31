"""Preflight packets, replay the saved edits and inject independent hidden errors."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess

from experiments.stage61.__main__ import PKG, digest, require
from ..holdout import original
from ..stage52.fixtures import copy_fixture
from . import HERE, ORDER, SCENARIOS, SOURCE, TIMING, TOP, write_packet
from .grade import grade, invoke, public, review, expected, submission


def preflight(args, lock):
    info = {}
    for method in ("scenario", "timing"):
        key = "a-" + method
        task = args.out/key
        write_packet(key, task)
        require(public(task, args.compiler)["exit"] == 0, "original compiler error")
        info[method] = grade(key, task, task/"old", args.compiler, args.liberty, lock, original=True)
        require(next(iter(info[method].values()))["ports"]["tx_rst"]["min"] == "0.1", "old delay")
        for assignment in ("a-", "b-"):
            try:
                grade(assignment+method, task, task/"new", args.compiler, args.liberty, lock)
            except ValueError as exc:
                require(str(exc) in ("wrong scenario delay", "wrong physical delay", "changed hardware"),
                        f"unrelated template fault: {exc}")
            else:
                raise ValueError("new checks accepted unchanged packet")
    require(info["scenario"] == info["timing"], "original reports differ")
    return info


def faults(key, path, out, compiler, liberty, lock):
    # Independently alter an unsubmitted copy. Passing STA cannot detect a stale,
    # internally consistent budget. Check the physical result against the task.
    f = SCENARIOS[1]
    native = key.endswith("timing")
    reset = "rx_rst" if key.startswith("a-") else "sink_clear"
    errors = {}
    for defect in ("stale", "clock", "formal", "duplicate" if native else "missing"):
        work = out/defect
        shutil.copytree(path, work)
        constraints = work/(TIMING if native else f)
        text = constraints.read_text()
        if defect == "formal":
            top = work/TOP
            top.write_text(top.read_text().replace("rx_rst = ", "missing = "))
            result = public(work, compiler)
            require(result["exit"] != 0, "changed formal accepted")
            errors[defect] = result["diagnostic"].splitlines()[0]
            continue
        if defect == "duplicate":
            (work/f).write_text((work/f).read_text()+f'\n[resets.{reset}]\n'
                                'clock = "rx_clk"\nmin_ns = "0.1"\nmax_ns = "0.2"\n')
        elif defect == "missing":
            constraints.write_text(text.split(f"[resets.{reset}]")[0])
        else:
            head, marker, tail = text.partition(f"reset {reset} " if native else f"[resets.{reset}]")
            require(marker, "missing editable control")
            if defect == "clock":
                tail = tail.replace("rx_clk", "tx_clk", 1)
            elif native:
                tail = re.sub(r"max +\S+", "max 0.6ns", tail, count=1)
            else:
                tail = re.sub(r'max_ns *= *"[^"]+"', 'max_ns = "0.6"', tail, count=1)
            constraints.write_text(head+marker+tail)
        if defect == "stale":
            actual = invoke(work, f, work/"report", compiler, liberty, lock)
            try:
                review(actual, expected(key, False), True)
            except ValueError as exc:
                require(str(exc) == "wrong physical delay", str(exc))
                errors[defect] = str(exc)
            else:
                raise ValueError("undetected wrong budget")
        elif native and defect == "clock":
            require("E_TIMING_TARGET" in public(work, compiler)["diagnostic"], "wrong clock")
            errors[defect] = "E_TIMING_TARGET"
        else:
            message = invoke(work, f, work/"report", compiler, liberty, lock, rejected=True)
            code = "E_RESET" if defect == "clock" else "E_BUDGET"
            require(code in message, message[:300])
            errors[defect] = code
    return errors


def score(args, lock, key):
    result = dict(passed=False, attempts={})
    for attempt, limit in (("first", 300), ("retry", 120)):
        answer = original(HERE/"answers")/key/attempt
        if not answer.is_dir():
            result["error"] = f"missing {attempt}"
            break
        path = copy_fixture(answer, args.out/"inputs"/key/attempt)
        reviewed = path/"reviewed.toml"
        reviewed.write_text(reviewed.read_text().replace(".xdl$", ".xumi$"))
        if not all((path/f).is_file() for f in ("start", "end", "extra.json", *SOURCE)):
            result["error"] = f"missing {attempt}"
            break
        item = submission(key, path, limit)
        result["attempts"][attempt] = item
        item["public"] = public(path, args.compiler)
        if not item["within_budget"] or item["extra"]:
            result["error"] = "time or scope"
            break
        if item["public"]["exit"]:
            continue
        out = args.out/key
        try:
            result["checks"] = grade(key, path, out, args.compiler, args.liberty, lock)
        except (ValueError, KeyError) as error:
            result["error"] = str(error)
            break
        result["faults"] = faults(key, path, out, args.compiler, args.liberty, lock)
        result["passed"] = True
        break
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("out", "compiler", "liberty"):
        cli.add_argument("--"+key, required=True, type=Path)
    cli.add_argument("--preflight", action="store_true")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(parents=True)
    lock = args.out/"lock.json"
    subprocess.run([args.compiler, "--extension", PKG, "--emit", "extension-lock", "-o", lock], check=True)
    results = dict(compiler=digest(args.compiler), package=digest(lock))
    if args.preflight:
        results["templates"] = preflight(args, lock)
        name = "templates.json"
    else:
        results["answers"] = {k: score(args, lock, k) for k in ORDER}
        name = "results.json"
    (args.out/name).write_text(json.dumps(results, indent=2, sort_keys=True)+"\n")
    if args.compare:
        old = json.loads((HERE/name).read_bytes())
        if old["compiler"] != results["compiler"]:
            print("compiler SHA-256 changed", old["compiler"], results["compiler"])
            old["compiler"] = results["compiler"]
        require(results == old, "different observations")
    print(name, {k: row["passed"] for k, row in results.get("answers", {}).items()})


if __name__ == "__main__":
    main()
