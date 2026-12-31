"""Interleave an edit of a local enum in the caller and the selected module."""
from contextlib import ExitStack
from itertools import permutations
import json
from os import getloadavg, sched_getaffinity
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.constant_math.hold.timing import exchange, session
from experiments.stage78lang.replay import require
from . import HERE, PLAIN, flow
from .specialize import SOURCE, specialize


def measure(work, exe):
    source = (HERE / "flow/stream.xum").read_text()
    query = (PLAIN / "frame_mark.xum").read_text().replace("uint[2 + K]", "uint[$packed_width(Mark) + K]")
    template = SOURCE.read_text()
    names = ("direct", "control", "generic")
    forms = {name: template if name == "generic" else query for name in names}
    vectors = flow.vectors(4)[:8]
    expected = [dict(sample=i, before=row.get("before"), after=row["expect"])
                for i, row in enumerate(vectors, 1)]
    expected.append(dict(checked=len(vectors), engine="interpreter", samples=len(vectors), status="ok"))
    (work / "rows.jsonl").write_text("".join(json.dumps(v)+"\n" for v in vectors))
    top, leaf = "stream.xum", "frame_mark.xum"
    req = dict(version=1, top=top, libs=[leaf], sim="rows.jsonl", emit=[])
    results = dict(cpu=sorted(sched_getaffinity(0)), initial_load=getloadavg()[0])
    for name in names:
        results[name] = dict(elapsed_ns=[], expansion_ns=[], peak_kib=[])
    with ExitStack() as stack:
        processes = {n: stack.enter_context(session(exe, work, "sim")) for n in names}
        for i, order in enumerate([names, *list(permutations(names))*17]):
            for name in order:
                changed = forms[name].replace("End", "Stop") if i % 2 else forms[name]
                caller = source.replace("End", "Stop") if i % 2 else source
                start = perf_counter_ns()
                code = specialize(changed, "Mark") if name == "generic" else changed
                expanded = perf_counter_ns() - start
                files = {str(work/top): caller, str(work/leaf): code}
                packet = (json.dumps(dict(req, overlays=files))+"\n").encode()
                row, ns, peak = exchange(processes[name], packet, start)
                require(row["ok"] and row["trace"] == expected and len(row["rebuilt"]) == 2, row)
                if i:
                    results[name]["elapsed_ns"].append(ns)
                    results[name]["expansion_ns"].append(expanded)
                    results[name]["peak_kib"].append(peak)
    results["final_load"] = getloadavg()[0]
    return results


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(json.dumps(measure(Path(tmp), Path(sys.argv[1]).resolve(strict=True))))
