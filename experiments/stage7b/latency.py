"""Time saving a Pair constraint through checking the CLI or session response.

Both paths include write + close (no fsync), transport and independent checks.
Restoring the baseline, warming the session and comparing the complete responses
to one another are outside each timer. Cold includes process startup and exit.
"""
import argparse
import csv
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage5.runner import edit
from ..stage6a.oracle import _unique_object
from ..stage6c.runner import success, verify_error
from ..stage7a.runner import invoke
from ..stage7a.session import check_cache, request
from .oracle import BOARD, WIDE, TOP, MID, LEAF, Case
from .session import check_output, check_reply, check_target


CONFLICT = Case("conflict", code="E_TIMING_CONFLICT",
                details=("Pair.wide", "wide.xdlt:2:5", "Pair.xdlt:2:5", "10ns", "20ns"))
EDITS = (("board", "Pair.xdlt", BOARD, edit(BOARD, "max 0.6ns", "max 0.7ns")),
         ("conflict", "wide.xdlt", WIDE, edit(WIDE, "10ns", "20ns")))


def validate(label, *, warm=None, cold=None):
    if label == "conflict":
        if warm is not None:
            if warm.get("ok") is not False or "timing" in warm:
                raise ValueError("expected a failed session without timing")
            cold = subprocess.CompletedProcess([], 1, "", warm["error"])
        verify_error(CONFLICT, cold)
        return
    if warm is None:
        warm = {"timing": json.loads(success(cold), object_pairs_hook=_unique_object)}
    else:
        check_cache(warm, set(), {})
        if warm.get("timing_rebound") is not True:
            raise ValueError("board edit did not rebind timing")
    check_output(warm, "17/10")
    check_target(warm, "Pair.wide")


def samples(work, command, process, rounds):
    for index, (label, name, original, changed) in enumerate(EDITS):
        path = work / name
        for number in range(1, rounds + 1):
            order = ("warm", "cold") if (number + index) % 2 else ("cold", "warm")
            elapsed = {}
            for mode in order:
                path.write_text(original)
                if mode == "warm":
                    check_output(request(process, {}, "timing"), "8/5")
                start = perf_counter_ns()
                path.write_text(changed)
                if mode == "warm":
                    warm = request(process, {}, "timing")
                    validate(label, warm=warm)
                else:
                    cold = invoke(work, command, "--emit", "timing")
                    validate(label, cold=cold)
                elapsed[mode] = perf_counter_ns() - start
            details = (CONFLICT.code, *CONFLICT.details) if label == "conflict" else ()
            check_reply(warm, cold, "timing", {}, set(), True, details)
            yield label, number, order[0], elapsed["cold"], elapsed["warm"]
        path.write_text(original)


def measure(binary, rounds):
    if rounds < 1:
        raise ValueError("rounds must be positive")
    with TemporaryDirectory() as directory:
        work = Path(directory)
        for name, text in (("Pair.xdl", TOP), ("Lane.xdl", MID), ("Counter.xdl", LEAF),
                           ("Pair.xdlt", BOARD), ("wide.xdlt", WIDE)):
            (work / name).write_text(text)
        command = [binary.resolve(), "Pair.xdl", "--lib", "Lane.xdl", "--lib", "Counter.xdl",
                   "--timing", "Pair.xdlt", "--timing", "wide.xdlt"]
        with subprocess.Popen([*command, "--session"], cwd=work, env={"PATH": ""},
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as process:
            try:
                rows = list(samples(work, command, process, rounds))
                streams = process.communicate(timeout=15)
                if process.returncode != 1 or any(streams):
                    raise ValueError(f"unexpected session exit {process.returncode}: {streams}")
                return rows
            finally:
                if process.poll() is None:
                    process.kill()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--rounds", type=int, default=101)
    cli.add_argument("--csv", type=Path, required=True)
    args = cli.parse_args()
    if args.csv.exists() and args.csv.samefile(args.compiler):
        cli.error("output would overwrite compiler")
    rows = measure(args.compiler, args.rounds)
    with args.csv.open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("edit", "round", "first", "cold_ns", "warm_ns"))
        writer.writerows(rows)


if __name__ == "__main__":
    main()
