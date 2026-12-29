"""Replay the sealed two-slot reservation and independent print-job edits."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from xdl_tools.properties import Cover, Ordered, Stable, replay
from xdl_tools.verify.formal import READ, run

from .answers import explicit, property
from .grade import check_pins, equal, paired, score
from .oracle import FAULTS, RESERVATIONS, expected, reservation, stall_first


HERE = Path(__file__).parent
ORDER = Ordered("number", "returned", accept=("reserve", "space"),
                deliver=("offered", "reclaim"), cancel="cancel")
HOLD = Stable("offered", "reclaim", fields=("returned",), cancel="cancel")
RETURN_PINS = Cover(("offered", "reclaim"))


def designs(compiler, root):
    original = HERE / "lease.xdl"
    commands = {"original": [compiler, original]}
    source = original.read_text()
    for name, (old, new) in FAULTS.items():
        equal(name, source.count(old), 1)
        path = root / name / original.name
        path.parent.mkdir()
        path.write_text(source.replace(old, new))
        commands[name] = [compiler, path]
    return commands


def occupancy(command, rows, probe):
    source = command[1]
    equal(command, probe["engine"], "iverilog")
    signal = probe["signals"]["lease.used"]
    equal(source, Path(signal["file"]), source)
    equal(source, signal["width"], 2)
    line = source.read_text().splitlines()[signal["line"] - 1]
    equal(source, line.strip(), "reg used: uint[2] = 0")
    for n, (row, sample) in enumerate(zip(rows, probe["samples"], strict=True), 1):
        equal(source, sample["sample"], n)
        before = {"lease.used": row[3]} if n > 1 else None
        equal((source, n, "before"), sample["before"], before)
        equal((source, n, "after"), sample["after"], {"lease.used": row[4]})


def reservations(name, command):
    report = {}
    for test, sequence in RESERVATIONS.items():
        rows = list(reservation(sequence, name))
        inputs = check_pins(command, rows)
        gold = expected(rows)
        result = replay(command, ORDER, inputs, probes=("lease.used",))
        score((name, test, "order"), result, gold)
        occupancy(command, rows, result["probes"])
        if result["first"]:
            equal((name, test), result["first"]["signal"], "returned")
        stall = replay(command, HOLD, inputs)
        failure = stall_first(rows)
        score((name, test, "stall"), stall, {"first": failure})
        equal((name, test), stall["status"] == "counterexample", bool(failure))
        # Cover measures pins, even on cancellation. This is not a transaction count.
        hits = [n for n, (pins, prior, *_) in enumerate(rows, 1)
                if not pins["rst"] and pins["reclaim"] and prior["offered"]]
        cover = replay(command, RETURN_PINS, inputs)
        score((name, test, "cover"), cover,
              dict(status="covered" if hits else "not_triggered", hits=len(hits),
                   first_hit=hits[0] if hits else None))
        report[test] = dict(order=gold, stability=stall["status"], changed=failure, hits=hits)
    return report


def hardware(command):
    return {fmt: run([*command, "--emit", fmt]) for fmt in READ}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", default="target/release/xdl")
    compiler = cli.parse_args().compiler
    with TemporaryDirectory() as directory:
        commands = designs(compiler, Path(directory))
        jobs = [compiler, HERE / "edit/print_jobs.xdl"]
        all_commands = dict(commands, print_jobs=jobs)
        before = {key: hardware(cmd) for key, cmd in all_commands.items()}
        held = {key: reservations(key, cmd) for key, cmd in commands.items()}
        edits = paired(jobs, [explicit.monitor, property.monitor])
        cells = {}
        for key, cmd in all_commands.items():
            equal(key, hardware(cmd), before[key])
            cells[key] = Counter(re.findall(r"^  cell (\S+) ", before[key]["gates"], re.M))
        print(json.dumps(dict(reservations=held, print_jobs=edits, cells=cells), indent=2))


if __name__ == "__main__":
    main()
