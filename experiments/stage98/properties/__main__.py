"""Run the same edits through endpoint checks, observed properties and Xumi replay."""

import argparse
import json
from pathlib import Path
from shutil import copytree
import subprocess
from tempfile import TemporaryDirectory

from experiments.rtl_map.audit import require
from experiments.stage6a.oracle import _check, _unique_object
from experiments.stage94 import spec
from xumi_tools.observe import Difference, points
from xumi_tools.wiring import read_contract
from xumi_tools.wiring.check import exports, verify

from .checks import admission, attribution, debt, enqueue, grants, stable
from .mutations import FAULTS, apply
from .oracle import expected, stimuli

HERE = Path(__file__).parent
TRIALS = HERE.parents[1] / "stage94" / "xumi"


def run(command, *options):
    return subprocess.run([*command, *options], text=True, capture_output=True, timeout=30)


def observe(command, work, rows):
    """Run without expected values so checks can disagree without truncating the trace."""
    path = work / "drives.jsonl"
    path.write_text("".join(json.dumps(dict(inputs=row["inputs"])) + "\n" for row in rows))
    result = run(command, "--sim", path)
    require(result.returncode == 0 and not result.stderr, result.stderr)
    lines = result.stdout.splitlines()
    _check(lines.pop(), dict(engine="interpreter", samples=len(rows), checked=0, status="ok"),
           "completion")
    actual, reference = [], []
    for index, (line, row) in enumerate(zip(lines, rows, strict=True), 1):
        out = json.loads(line, object_pairs_hook=_unique_object)
        require(out["sample"] == index and out.keys() == {"sample", "before", "after"}, line)
        require((out["before"] is None) == (index == 1), line)
        for phase in ("before", "after"):
            if index == 1 and phase == "before":
                continue
            pins = out[phase]
            require(pins.keys() == row["expect"].keys() and
                    all(type(n) is int for n in pins.values()), line)
        actual.append((row["inputs"], out["after"], out["before"]))
        reference.append((row["inputs"], row["expect"], row.get("before")))
    return list(points(actual, reference, reset="rst"))


def first(check, *args, **kwargs):
    try:
        return dict(coverage=check(*args, **kwargs))
    except Difference as error:
        sample, phase, field, want, got = error.key
        return dict(sample=sample, phase=phase, field=field, expected=want, actual=got,
                    rule=error.rule)


def transaction(trace):
    for p in trace:
        p.match("transaction", tuple(p.reference))
    return len(trace)


def native(command, work, rows, mismatch):
    path = work / "replay.jsonl"
    n = mismatch.get("sample", len(rows))
    prefix = rows[:n]
    path.write_text("".join(json.dumps(row) + "\n" for row in prefix))
    result = run(command, "--sim", path)
    lines = result.stdout.splitlines()
    if "sample" in mismatch:
        message = ("E_MISMATCH: sample {sample} phase={phase} signal={field} "
                   "expected={expected} actual={actual} inputs=").format(**mismatch)
        require(result.returncode == 1 and message in result.stderr, result.stderr)
        inputs, _ = json.JSONDecoder().raw_decode(result.stderr.split(message, 1)[1])
        require(inputs == prefix[-1]["inputs"], inputs)
        prefix = prefix[:-1]
    else:
        require(result.returncode == 0 and not result.stderr, result.stderr)
        _check(lines.pop(), dict(engine="interpreter", samples=n, checked=n, status="ok"),
               "native completion")
    for index, (line, row) in enumerate(zip(lines, prefix, strict=True), 1):
        _check(line, dict(sample=index, after=row["expect"], before=row.get("before")), "prefix")
    return result.stderr.strip().replace(f"{work}/", "") or dict(checked=n)


def wiring(compiler, source, library, *, inverted=False):
    ir, mapping = exports(compiler, source, library_roots=[library])
    contract, layouts = read_contract(HERE / "wiring.json")
    if inverted:
        contract["checks"]["Merge.payload"] = ["bind", 3, ["mux", ["!", "choose_b"], "a", "b"]]
    try:
        return len(verify(contract, layouts, ir, mapping)["checked"])
    except ValueError as error:
        return str(error).replace(f"{source.parent}/", "")


def monitors(trace):
    return dict(transaction=first(transaction, trace),
                grants=first(grants, trace), stream=first(stable, trace),
                ownership=first(attribution, trace, lanes=("a", "b"), capacity=1),
                balance=first(debt, trace, capacity=1, accepts=admission, compare_occupancy=True),
                deadline=first(debt, trace, capacity=1, accepts=admission, compare_occupancy=False))


def prefixes(trace, capacity, accepts, statuses):
    """Observe a short replay ending at each of the selected rising edges."""
    outcomes = {}
    for sample, expected_status in statuses.items():
        report = debt(trace[:sample * 2 - 1], capacity=capacity, accepts=accepts,
                      compare_occupancy=True)
        require(report["status"] == expected_status, (sample, report))
        outcomes[str(sample)] = {k: report[k] for k in ("status", "pending", "wait", "breaks")}
    return outcomes


def public_edits(compiler, work):
    source = work / "Merge.xum"
    library = copytree("stdlib", work / "lib")
    slot = library / "std" / "stored.xum"
    body = (HERE / "Merge.xum").read_text()
    original_slot = slot.read_text()
    command = [compiler, source, "--library-root", library]
    rows = expected(stimuli())
    require(rows[:11] == list(map(json.loads, (HERE / "short.jsonl").read_text().splitlines())),
            "standalone sample no longer matches input-only oracle")
    trials = {}
    for edit in ("clean", *FAULTS, "inverted", "restored"):
        top, child = body, original_slot
        if edit == "reset":
            child = apply(original_slot, edit)
        elif edit == "inverted":
            top = body.replace("choose_b ? b : a", "!choose_b ? a : b")
        elif edit in FAULTS:
            top = apply(body, edit)
        source.write_text(top)
        slot.write_text(child)
        checked = wiring(compiler, source, library)
        if edit in ("swap", "stall", "lost", "inverted"):
            require(isinstance(checked, str) and "expected" in checked and "got" in checked,
                    (edit, checked))
        else:
            require(checked == 9, (edit, checked))
        trace = observe(command, work, rows)
        report = monitors(trace)
        mismatch = report["transaction"]
        if edit in FAULTS:
            require("sample" in mismatch, (edit, mismatch))
        else:
            require(all("coverage" in row for row in report.values()), report)
        trials[edit] = dict(wiring=checked, **report, native=native(command, work, rows, mismatch))
        if edit == "inverted":
            trials[edit]["updated_contract"] = wiring(compiler, source, library, inverted=True)
            require(trials[edit]["updated_contract"] == 9, trials[edit])
    require(trials["clean"] == trials["restored"], "failed restoration")
    outcomes = prefixes(trace, 1, admission, {1: "untriggered", 2: "pending", 3: "premise_absent",
                                              5: "observed", 9: "cancelled"})
    probes = {
        "syntax": ("drive vo =", "assert slot.valid_out\n        drive vo =", "E_SYNTAX"),
        "reset_data": ("= slot.ready_in &", "= !rst & slot.ready_in &", "E_RESET"),
        "reset_binding": ("rst = rst,", "rst = rst & !ro,", "E_RESET"),
    }
    errors = {}
    for name, (old, new, code) in probes.items():
        source.write_text(body.replace(old, new))
        result = run(command, "--emit", "ir")
        require(result.returncode == 1 and f": {code}:" in result.stderr and not result.stdout,
                result.stderr)
        errors[name] = result.stderr.strip().replace(f"{work}/", "")
    return dict(samples=len(rows), edits=trials, probes=errors, prefixes=outcomes)


def cross_check(compiler, work):
    """Replay the public FIFO and round-robin contracts without Merge-specific assumptions."""
    reports = {}
    for key in (*spec.FIFO, *spec.ARB):
        if key in spec.FIFO:
            w, depth, replace = spec.FIFO[key]
            design = TRIALS / "fifo.xum"
            args = ["-P", f"W={w}", "-P", f"D={depth}", "-P", f"POLICY={1+replace}"]
        else:
            design = TRIALS / "arb.xum"
            args = ["-P", f"N={spec.ARB[key]}"]
        rows = [dict(inputs=pins, before=pre, expect=post) for pins, pre, post in spec.cases(key)]
        trace = observe([compiler, design, *args], work, rows)
        report = dict(points=transaction(trace))
        if key in spec.FIFO:
            report["stream"] = stable(trace)
            report["drain"] = debt(trace, capacity=depth, accepts=enqueue, compare_occupancy=True)
            require(report["drain"]["pending"] == 0, report)
            if key == "fifo0":
                report["prefixes"] = prefixes(trace, depth, enqueue,
                                               {7: "incomplete", 8: "premise_absent"})
        else:
            report["grants"] = grants(trace, ready="ro")
            require(len(report["grants"]["contested"]) == spec.ARB[key], report)
            unlocked = work / "Trial.xum"
            unlocked.write_text(design.read_text().replace("next held = ro ? 0 : winner",
                                                           "next held = 0"))
            faulty = observe([compiler, unlocked, *args], work, rows)
            report["unlocked"] = first(grants, faulty, ready="ro")
            require(report["unlocked"].get("rule") == "grant.hold", report)
        reports[key] = report
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="admission-") as tmp:
        work = Path(tmp)
        result = public_edits(args.compiler, work)
        result["stage94"] = cross_check(args.compiler, work)
        print(json.dumps(result, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
