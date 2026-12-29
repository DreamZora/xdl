"""Grade the held-out response rules against independent pin and event histories."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

from xdl_tools.properties import Response, replay
from xdl_tools.properties.formal import check
from xdl_tools.verify.formal import READ, interface, run
from xdl_tools.verify.trials import simulate

from .answers import explicit, property
from .oracle import ARCHIVES, RESERVATIONS, archive, booking, expected, requests


HERE = Path("experiments/stage109/hold")
RULE = Response("admit", "ticket", 3)


def equal(actual, wanted, case):
    if actual != wanted:
        raise ValueError(f"{case}: expected {wanted}, got {actual}")


def verify_pins(cmd, rows):
    frames = simulate(cmd, interface(cmd), [pins for pins, _ in rows])
    for frame, (_, obs) in zip(frames, rows, strict=True):
        equal(frame.before, None if frame.step == 1 else obs, (cmd, frame.step))


def score(case, result, gold):
    actual = {k: result[k] for k in gold}
    if actual["first"]:
        actual["first"] = {k: actual["first"][k] for k in ("sample", "triggered_at", "phase")}
    equal(actual, gold, case)


def reservation(cmd, variant, inputs, result):
    rows = list(booking(inputs, variant))
    verify_pins(cmd, rows)
    score((variant, inputs), result, expected(rows, "admit", "ticket"))
    if result["first"]:
        first = result["first"]
        equal((first["signal"], first["expected"], first["actual"]), ("ticket", 1, 0), cmd)
        drivers = {row["path"]: row["driver"] for row in result["trace"]["rows"]
                   if row["path"] in ("booking.ticket", "booking.issued")}
        for path, token in [("booking.ticket", "drive ticket"), ("booking.issued", "let issued")]:
            driver = drivers[path]
            equal(Path(driver["file"]), cmd[1], path)
            equal(cmd[1].read_text().splitlines()[driver["line"] - 1].strip().startswith(token),
                  True, driver)
    return result["status"]


def formal(commands, target):
    ok = commands["ok"]
    faulty = commands["broken"]
    report = {}
    for name, cmd, rule, status in [
        ("original", ok, RULE, "proved"),
        ("permit_high", [ok[0], HERE / "always_permit.xdl", "--lib", faulty[1]],
         Response("admit", "ticket", 1), "proved"),
        ("no_booking", [ok[0], HERE / "idle.xdl", "--lib", faulty[1]], RULE, "not_triggered"),
    ]:
        result = check(cmd, rule, target=target, depth=8)
        equal(result["status"], status, result)
        report[name] = status
    for variant in ("broken", "delayed"):
        cmd = commands[variant]
        shallow = check(cmd, RULE, target=target, depth=4)
        equal(shallow["status"], "bounded", shallow)
        hit = check(cmd, RULE, target=target, depth=8)
        equal(hit["status"], "counterexample", hit)
        # A SAT model need not be the shortest witness. Score its actual inputs.
        inputs = hit["inputs"]
        reservation(cmd, variant, inputs, hit["replay"])
        recovered = reservation(ok, "ok", inputs, replay(ok, RULE, inputs))
        report[variant] = dict(depth4=shallow["status"], depth8=hit["status"],
                               inputs=inputs, first=hit["replay"]["first"], restored=recovered)
    return report


def paired(cmd):
    report = {}
    for case, text in ARCHIVES.items():
        rows = list(archive(text))
        verify_pins(cmd, rows)
        gold = expected(rows, "accepted", "saved")
        for submission in (property, explicit):
            result = submission.monitor(cmd, [pins for pins, _ in rows])
            score((submission.__name__, case), result, gold)
        report[case] = gold["status"]
    return report


def outputs(cmd):
    return {fmt: run([*cmd, "--emit", fmt]) for fmt in READ}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", default="target/release/xdl")
    compiler = cli.parse_args().compiler
    commands = {variant: [compiler, HERE / sub / "booking.xdl"]
                for variant, sub in [("ok", ""), ("broken", "broken"), ("delayed", "delayed")]}
    designs = dict(commands, archive=[compiler, HERE / "edit/archive.xdl"])
    before = {key: outputs(cmd) for key, cmd in designs.items()}
    simulations = {}
    for variant, cmd in commands.items():
        simulations[variant] = {}
        for case, text in RESERVATIONS.items():
            inputs = requests(text)
            result = replay(cmd, RULE, inputs)
            simulations[variant][case] = reservation(cmd, variant, inputs, result)
    results = {fmt: formal(commands, fmt) for fmt in READ}
    edits = paired(designs["archive"])
    cells = {}
    for key, cmd in designs.items():
        equal(outputs(cmd), before[key], key)
        cells[key] = Counter(re.findall(r"^  cell (\S+) ", before[key]["gates"], re.M))
    print(json.dumps(dict(sim=simulations, formal=results, paired=edits, cells=cells), indent=2))


if __name__ == "__main__":
    main()
