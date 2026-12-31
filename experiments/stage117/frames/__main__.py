"""Compare the same packetizer with stage-97 and stage-117 flow components."""
import argparse
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory

from experiments.baselines.runner import check_fault
from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text, verify_trace
from experiments.stage7a.runner import invoke
from experiments.stage78lang import require
from experiments.stage91.widths.cost import FORMATS
from experiments.stage97.additions.routing.__main__ import hardware
from experiments.stage108.combine.__main__ import backpressure
from .oracle import project

HERE = Path(__file__).resolve().parent
EXPERIMENTS = HERE.parents[1]
TOP = "code_frames.xum"
LEGACY = EXPERIMENTS / "stage97/components/lib"
GEAR = EXPERIMENTS / "stage97/additions/gear/lib"
PIPE = EXPERIMENTS / "stage96"
FAULTS = {
    "wrong_lane": ("data_b = slice(symbols, 2 * W - 1, W)", "data_b = slice(symbols, W - 1, 0)", (26, "after", "data", 57, 58)),
    "lost_tail": ("bit_at(pair.data_out, 3) & !tail", "bit_at(pair.data_out, 3)", (2, "after", "filtered", 0, 1)),
    "unpaired": ("valid_in = pair.valid_out & !skip", "valid_in = arb.valid_out & !skip", (5, "after", "valid", 1, 0)),
    "ignore_stop": ("stop = stop", "stop = 0", (97, "after", "taken", 0, 1)),
    "no_withdrawal": ("flush = flush", "flush = 0", (9, "before", "valid", 0, 1)),
    "padded_count": ("drive count = slice(line.dst.data, O + C - 1, O)",
                     "drive count = line.dst.valid ? O : 0", (5, "after", "count", 5, 7)),
}


def adapt(text, root):
    if root == LEGACY:
        for old, new in (("import trial.flow", "import trial.queues\nimport trial.arb"),
                         ("flow.merge", "arb.round_robin"),
                         ("ready_out = pair.ready_a", "sink_ready = pair.ready_a"),
                         ("flow.join", "queues.join2"), ("arb.valid_out", "arb.offer"),
                         ("arb.data_out", "arb.payload"), ("arb.ready_a", "arb.take_a"),
                         ("arb.ready_b", "arb.take_b")):
            text = edit(text, old, new)
    elif (root / "std/flow.xum").exists():
        text = edit(text, "import trial.flow", "import std.flow")
    return text


def command(exe, root, case):
    cmd = [exe, TOP, "--library-root", root, "--library-root", GEAR,
           "--lib", PIPE / "pipeline.xum", "--lib", PIPE / "slot.xum"]
    for key, value in case.params.items():
        cmd += ["-P", f"{key}={value}"]
    return cmd


def check(work, exe, case, root, change=None, *, links=False):
    folder = HERE / "links" if links else HERE
    top = (folder / TOP).read_text()
    if change:
        old, new, fault = change
        top = edit(top, old, new)
    else:
        fault = None
    (work / TOP).write_text(adapt(top, root))
    cmd = command(exe, root, case)
    if links:
        cmd.extend(("--lib", folder / "filter.xum", "--lib", folder / "repack.xum"))
    expected = 0 if root == LEGACY else {3: 0, 1: 1, 6: 2}[case.params["W"]]

    def run(*args):
        result = invoke(work, cmd, *args)
        notices = result.stderr.splitlines()
        require(result.returncode == 0 and len(notices) == expected
                and all(": NOTICE N_UNVERIFIED_PARAMS:" in line for line in notices),
                result.stderr)
        return result.stdout

    if fault:
        check_fault(invoke(work, cmd, "--sim", "input.jsonl"), cmd, case, fault)
    else:
        verify_trace(case, run("--sim", "input.jsonl"))
    cost = {}
    for fmt, reader in FORMATS.items():
        artifact = run("--emit", fmt)
        cost[fmt] = hardware(work, case, fmt, reader, artifact, fault)
        if not fault:
            module = json.loads((work / "cells.json").read_text())["modules"][case.name]
            cost[fmt]["ack_depth"] = backpressure(module)
    return cost


def price_idle(work, exe, case, root):
    # Private probes: change just one idle-output contract at a time.
    family = "std" if (root / "std/flow.xum").exists() else "trial"
    lib = work / "probe"
    copytree(root, lib)
    leaf = lib / family / "merge.xum"
    original = leaf.read_text()
    versions = {
        "unmasked_data": ("valid ? (choose_b ? data_b : data_a) : 0", "choose_b ? data_b : data_a"),
        "idle_a_only": ("ready_out & (choose_b | !valid_a)", "ready_out & choose_b"),
    }
    prices = {}
    for name, (old, new) in versions.items():
        leaf.write_text(edit(original, old, new))
        metrics = check(work, exe, case, lib)
        prices[name] = {fmt: stat["combinational"] for fmt, stat in metrics.items()}
    return prices


def replay(exe, root):
    results = {}
    for params in [(3, 7, 2), (3, 7, 1), (1, 8, 2), (6, 3, 3)]:
        case, counts = project(*params)
        item = dict(samples=len(case.vectors), counts=counts)
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "input.jsonl").write_text(vectors_text(case))
            if params == (3, 7, 2):
                item["faults"] = {}
                for name, change in FAULTS.items():
                    check(work, exe, case, root, change)
                    item["faults"][name] = change[-1]
            item["legacy"] = check(work, exe, case, LEGACY)
            item["current"] = check(work, exe, case, root)
            item["idle_probes"] = price_idle(work, exe, case, root)
        results[case.key] = item
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--library-root", type=Path, default=HERE.parent / "lib")
    args = parser.parse_args()
    print(json.dumps(replay(args.compiler.resolve(strict=True),
                            args.library_root.resolve(strict=True)), indent=2))
