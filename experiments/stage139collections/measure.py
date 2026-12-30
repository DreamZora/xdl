"""Interleave each collection edit with two explicit controls using one compiler."""
import argparse
import json
import os
from pathlib import Path
from select import select
from shutil import copy
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage6a.oracle import vectors_text, verify_trace
from ..stage78lang import require
from ..stage92.integration.measure import session
from ..stage97.components import FORMATS
from ..stage121.__main__ import replace
from . import ring, watchdog

HERE = Path(__file__).resolve().parent
KINDS = ("plain", "collections", "repeat")


def inputs(root, oracle, leaf, plain):
    root.mkdir()
    copy(HERE / leaf, root)
    old, new = (oracle.spec(edit)[0] for edit in [False, True])
    name = old.name + ".xdl"
    source = ((HERE / "plain" if plain else HERE) / name).read_text()
    (root / name).write_text(source)
    for case, filename in [(old, "base.jsonl"), (new, "edit.jsonl")]:
        # First correct samples, not the exhaustive suite in __main__.
        del case.vectors[32:]
        (root / filename).write_text(vectors_text(case))

    def request(key, decision, case, emit=()):
        filename = "base.jsonl" if case == old else "edit.jsonl"
        data = dict(version=1, top=name, libs=[leaf], emit=emit, sim=filename,
                    overlays={str(root / name): replace(source, decision)})
        if key == "build":
            del data["sim"]
        return key, (json.dumps(data) + "\n").encode(), case

    edits, _, rejected = oracle.edits(plain)
    return [request("open", [], old), request("reuse", [], old),
            request("error", rejected, None), request("edit", edits, new),
            request("emit", edits, new, list(FORMATS)), request("build", [], old)]


def measure(compiler, root, oracle, leaf):
    inputs_by_kind = {kind: inputs(root / kind, oracle, leaf, kind != "collections")
                      for kind in KINDS}
    results = {kind: [] for kind in KINDS}
    for turn in range(102):
        index = turn % 3
        for kind in KINDS[index:] + KINDS[:index]:
            values = {}
            origin = perf_counter_ns()
            with session(root / kind, compiler, faults=True) as proc:
                for action, data, case in inputs_by_kind[kind]:
                    start = perf_counter_ns() if action != "open" else origin
                    proc.stdin.write(data)
                    proc.stdin.flush()
                    require(select([proc.stdout], [], [], 15)[0], action)
                    raw = proc.stdout.readline()
                    values[action] = (perf_counter_ns() - start) // 1000
                    out = json.loads(raw)
                    if action == "build":
                        require(out["ok"] and not out.get("trace") and case.name in out["rebuilt"], action)
                    elif not case:
                        require(not out["ok"] and out["diagnostic"]["code"] ==
                                oracle.ERROR[kind != "collections"], action)
                    else:
                        require(out["ok"] and out["plan_reused"] == (action in ("reuse", "emit")), action)
                        verify_trace(case, "\n".join(map(json.dumps, out["trace"])))
                        if action == "emit":
                            require(all(out["artifacts"][fmt] for fmt in FORMATS), action)
                status = Path(f"/proc/{proc.pid}/status").read_text()
                values["peak_kib"] = int(status.split("VmHWM:")[1].split()[0])
            results[kind].append(list(values.values()))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    data = dict(affinity=sorted(os.sched_getaffinity(0)), start_load=os.getloadavg()[0],
                columns=["open_us", "reuse_us", "error_us", "edit_us", "emit_us", "build_us", "peak_kib"])
    for name, oracle, leaf in [("ring", ring, "lane.xdl"), ("watchdog", watchdog, "timer.xdl")]:
        with TemporaryDirectory() as directory:
            data[name] = measure(exe, Path(directory), oracle, leaf)
    print(json.dumps(dict(data, end_load=os.getloadavg()[0])))
