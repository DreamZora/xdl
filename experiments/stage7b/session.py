"""Check hardware and timing cache boundaries across successful and failed edits."""

import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..stage5.runner import edit
from ..stage6a.oracle import _unique_object
from ..stage7a.oracle import PAIR, LANE, COUNTER, EXAMPLES
from ..stage7a.session import BASE, MODES, WIDE, check_cache, compare, request

TARGETS = ("timing", *MODES)


def check_reply(warm, clean, mode, params, rebuilt, rebound, details=()):
    if details:
        if "timing" in warm:
            raise ValueError("failed request returned stale timing")
        compare(warm, clean, mode, details)
        return
    check_cache(warm, rebuilt, params)
    if warm.get("timing_rebound") is not rebound:
        raise ValueError(f"{mode}: expected timing_rebound={rebound}, got {warm.get('timing_rebound')}")
    if mode == "timing":
        if clean.returncode or clean.stderr:
            raise ValueError(f"cold timing failed: {clean.stderr}")
        report = json.loads(clean.stdout, object_pairs_hook=_unique_object)
        if json.dumps(warm.get(mode), sort_keys=True) != json.dumps(report, sort_keys=True):
            raise ValueError("stale session timing differs from clean report")
    else:
        compare(warm, clean, mode, ())


def check_output(snapshot, maximum, width=8):
    budgets = snapshot["timing"]["io_budgets"]
    output, = (b for b in budgets if b["port"] == "a")
    actual = (output["min_ns"], output["max_ns"], output["width"])
    if actual != ("-3/10", maximum, width):
        raise ValueError(f"unexpected output a budget {actual}")


def check_target(snapshot, target):
    bindings = snapshot["timing"]["clock_bindings"]
    sources = [(b["instance"], b["root_port"]) for b in bindings
               for source in b["sources"] if source["file"] == "wide.xumt"]
    if sources != [(target, "clk")]:
        raise ValueError(f"expected wide.xumt on {target}, got {sources}")


def unchanged(left, right):
    for mode in MODES:
        if left[mode] != right[mode]:
            raise ValueError(f"external constraints changed hardware in {mode}")


def edits(process, command, work):
    checked = []
    board = (work / "Pair.xumt").read_text()
    wide = (work / "wide.xumt").read_text()
    conflict = edit(wide, "20ns", "10ns")
    top = PAIR.read_text()
    inverted = edit(top, "run = en_a", "run = !en_a")

    def step(label, rebuilt=None, rebound=False, *, params=None, error=()):
        params = params or {}
        options = [arg for key, val in params.items() for arg in ("-P", f"{key}={val}")]
        result = {}
        for mode in TARGETS:
            row = request(process, params, mode)
            cold = subprocess.run([*command, *options, "--emit", mode], cwd=work, text=True,
                                  capture_output=True, timeout=15)
            first = mode == TARGETS[0]
            check_reply(row, cold, mode, params, rebuilt if first else set(),
                        first and rebound, error)
            if not error:
                result[mode] = row[mode]
        checked.append(dict(edit=label, error=error[0]) if error else
                       dict(edit=label, rebuilt=len(rebuilt), timing_rebound=rebound))
        return result

    baseline = step("cold", BASE, True)
    check_output(baseline, "8/5")
    if step("unchanged", set()) != baseline:
        raise ValueError("unchanged session did not reproduce the baseline")

    (work / "Pair.xumt").write_text(edit(board, "max 0.6ns", "max 0.7ns"))
    budget = step("budget", set(), True)
    unchanged(baseline, budget)
    check_output(budget, "17/10")

    (work / "wide.xumt").write_text(edit(wide, "Pair.wide", "Pair.narrow"))
    retarget = step("retarget", set(), True)
    unchanged(budget, retarget)
    check_target(budget, "Pair.wide")
    check_target(retarget, "Pair.narrow")
    (work / "wide.xumt").write_text(wide)
    if step("restore_wide", set(), True) != budget:
        raise ValueError("restored requirement did not reproduce the earlier report")

    # Check an isolated conflict, then the same error with a simultaneous
    # hardware edit. Neither failure can overwrite the previous snapshot.
    details = ("E_TIMING_CONFLICT", "Pair.wide", "wide.xumt:2:5", "Pair.xumt:2:5", "10ns", "20ns")
    (work / "wide.xumt").write_text(conflict)
    step("wide_conflict", error=details)
    (work / PAIR.name).write_text(inverted)
    step("mixed_failure", error=details)
    (work / PAIR.name).write_text(top)
    (work / "wide.xumt").write_text(wide)
    if step("rollback", set()) != budget:
        raise ValueError("mixed failure replaced a previous good snapshot")

    (work / "Pair.xumt").unlink()
    step("removed", error=("E_TIMING_FILE", "Pair.xumt"))
    (work / "Pair.xumt").write_text(board)
    if step("restore_board", set(), True) != baseline:
        raise ValueError("restored board did not reproduce the baseline")

    (work / PAIR.name).write_text(inverted)
    hardware = step("enable", {"Pair"}, True)
    if any(hardware[m] == baseline[m] for m in MODES):
        raise ValueError("missed hardware edit")
    wider = step("width", WIDE, True, params={"W": 16})
    check_output(wider, "8/5", 16)
    return dict(edits=checked, cold_comparisons=len(TARGETS) * len(checked))


def verify(compiler: Path):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        for path in (PAIR, LANE, COUNTER):
            (work / path.name).write_text(path.read_text())
        # Use 50% duty at 20 ns on both constraints. The documentation's
        # original 10 ns board uses a non-default falling edge at 4 ns.
        board = (EXAMPLES / "timing/Pair.xumt").read_text()
        board = edit(board, "period(10ns, rise = 0ns, fall = 4ns)", "20ns")
        (work / "Pair.xumt").write_text(board)
        wide = (EXAMPLES / "timing/wide.xumt").read_text()
        (work / "wide.xumt").write_text(edit(wide, "10ns", "20ns"))
        command = [compiler.resolve(), PAIR.name, "--lib", LANE.name, "--lib", COUNTER.name,
                   "--timing", "Pair.xumt", "--timing", "wide.xumt"]
        with subprocess.Popen([*command, "--session"], cwd=work, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                summary = edits(process, command, work)
                stdout, stderr = process.communicate(timeout=15)
                if process.returncode != 1 or stdout or stderr:
                    raise ValueError(f"session exit {process.returncode}, "
                                     f"unexpected output {stdout[:100]!r} {stderr[:100]!r}")
                return summary
            finally:
                if process.poll() is None:
                    process.kill()
