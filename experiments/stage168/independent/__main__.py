"""Compare independent line coding with the frozen group selector and both segment edits."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import require
from experiments.stage107.__main__ import write_rows
from experiments.stage140math.__main__ import hardware
from experiments.stage168.hold.__main__ import replay

from .oracle import workload
from .preflight import ARMS, ROOT, request, source, verify

FAULTS = {
    False: [
        ("swap_lanes", "last = tails", "last = shl(tails, 1) | shr(tails, 1)",
         (2, "before", "ending", 0, 1)),
        ("ignore_permit", "!tail | permit", "!tail | ready", (6, "before", "accepted", 0, 2)),
        ("inverted_phase", "line ^ !bit_at", "!line ^ !bit_at", (2, "before", "levels", 8, 7)),
    ],
    True: [
        ("reset_each_segment", "(tail ? 0 : d)", "(((arb.grant & tails) != 0) ? 0 : d)",
         (10, "after", "levels", 3, 12)),
    ],
}


def state_bits(ir, n, arm):
    def registers(unit):
        return {name: s["width"] for name, s in unit["signals"].items() if s["role"] == "register"}

    if arm == "library":
        units = ir["definitions"]
        caller = units["encoder"]
        call, = caller["instances"].values()
        arb = units[call["definition"]]
        require(len(units) == 2 and arb["module"] == "trial$packet$$group_arbiter"
                and arb["type_parameters"]["T"]["type"] == "uint[4]"
                and arb["parameters"]["N"] == n, list(units))
        require(registers(caller) == {"line": 1}, "unexpected state outside arbiter")
        bits = 1 + sum(registers(arb).values())
    else:
        require(registers(ir) == {"line": 1, "owner": n, "priority_mask": n}, "manual state")
        bits = 1 + 2*n
    require(bits <= 1 + 2*n, (arm, n, bits))
    return bits


def check(work, exe, jit, arm, n, join):
    text = source(arm, join).read_text()
    require(text.partition("{")[0] == source(arm, False).read_text().partition("{")[0],
            "changed signature")
    req = request(arm, n)
    (work / req["top"]).write_text(text)
    if arm == "library":
        copytree(ROOT, work / "lib")
        req["library_roots"] = ["lib"]
    inputs, outputs, rows, counts = workload(n, join=join)
    write_rows(work, rows, "inputs.jsonl")
    faults = []
    if arm == "library" and n == 2:
        for name, old, new, first in FAULTS[join]:
            require(text.count(old) == 1, name)
            change = dict(overlays={"/project/encoder.xdl": text.replace(old, new)})
            faults.append((name, change, first))
    good, *bad = replay(work, exe, req, rows, "interpreter", faults)
    replay(work, jit, req, rows, "orc", faults)
    bits = state_bits(good["ir"], n, arm)
    costs = hardware(work, "encoder", good, inputs, outputs, rows)
    for fmt, cost in costs.items():
        require(cost["flops"] <= bits and (n != 5 or cost["depth"] <= 30), (arm, n, fmt, cost))
    result = dict(round=4 if join else 3, arm=arm, n=n, cycles=len(rows), counts=counts,
                  state=bits, engines=["interpreter", "orc"], cost=costs)
    if faults:
        result["faults"] = {}
        for mutant, (name, _, first) in zip(bad, faults, strict=True):
            hardware(work, "encoder", mutant, inputs, outputs, rows, fault=first)
            result["faults"][name] = first
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("static_orc", type=Path)
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    jit = args.static_orc.resolve(strict=True)
    for arm in ARMS:
        with TemporaryDirectory() as tmp:
            verify(Path(tmp), exe, arm)
    for join in (False, True):
        for n in (2, 5):
            for arm in ARMS:
                with TemporaryDirectory() as tmp:
                    print(json.dumps(check(Path(tmp), exe, jit, arm, n, join)), flush=True)
