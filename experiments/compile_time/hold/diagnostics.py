"""Isolate the repeated MODE=3 diagnostic after a successful plotter build."""

from contextlib import ExitStack
from itertools import permutations
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.constant_math.hold.timing import exchange, session
from experiments.stage39c import require
from .timing import HERE, packets


def variants():
    source = (HERE/"plot"/"new.xum").read_text()
    inline = source.replace("if multiple(Y_LAST)", "if Y_LAST > 0")
    for axis in ("X", "Y"):
        inline = inline.replace(f"last_index({axis} - 1, PITCH, with_end(MODE))",
                                f"$floor_div({axis} - 1 + (MODE - 1) * (PITCH - 1), PITCH)")
    layout = inline[:inline.index("    const fn")] + inline[inline.index("    struct Point"):]
    width = layout.replace("$packed_width(Point)", "2 + YW + XW")
    return dict(old=(HERE/"plot"/"old.xum").read_text(), derived=width, layout=layout,
                unused=inline, called=source)


def cpu(proc):
    return int(Path(f"/proc/{proc.pid}/schedstat").read_text().split()[0])


def main(compiler):
    sources = variants()
    costs = {k: dict(ns=[], cpu_ns=[]) for k in sources}
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        requests = packets(Path(tmp))
        processes = {}
        outputs = {}
        for key, source in sources.items():
            folder = Path(tmp)/key
            folder.mkdir()
            (folder/"plot.xum").write_text(source)
            proc = stack.enter_context(session(compiler, folder, "error"))
            processes[key] = proc
            for phase in ("open", "change"):
                row, _, _ = exchange(proc, requests[phase], perf_counter_ns())
                require(row["ok"] and row["artifacts"] == outputs.setdefault(phase, row["artifacts"]),
                        (key, phase))
        for order in permutations(sources):
            for key in order:
                proc = processes[key]
                before = cpu(proc)
                row, elapsed, _ = exchange(proc, requests["error"], perf_counter_ns())
                costs[key]["cpu_ns"].append(cpu(proc)-before)
                costs[key]["ns"].append(elapsed)
                require(not row["ok"] and row["diagnostic"]["code"] == "E_CONSTRAINT"
                        and row["diagnostic"]["params"]["MODE"] == 3, row)
    print(json.dumps(dict(cpu=sorted(os.sched_getaffinity(0)), costs=costs)))


if __name__ == "__main__":
    import sys

    main(Path(sys.argv[1]).resolve(strict=True))
