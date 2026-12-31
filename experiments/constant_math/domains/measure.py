"""Compare two spellings on one compiler, or two compilers on the same source."""
from contextlib import ExitStack
from itertools import permutations
import json
import os
from pathlib import Path
from select import select
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from experiments.stage78lang import require
from experiments.stage92.integration.measure import session
from . import bank, uart

ORDERS = tuple(permutations(("explicit", "control", "derived")))
PHASES = ("open", "repeat", "change", "restore")


def prepare(work, pair, kind):
    version = "candidate" if kind == "derived" else "baseline"
    files = pair[0][version]
    require(files == pair[1][version], pair[0]["name"])
    for path, source in files.items():
        (work / path).write_text(source)
    top, *libs = files
    samples = []
    for n, case in enumerate(pair):
        rows = case["rows"]
        sample = f"{n}.jsonl"
        (work / sample).write_text("".join(json.dumps(r)+"\n" for r in rows))
        params = case["params" if kind == "derived" else "baseline_params"]
        req = dict(version=1, top=top, libs=libs, params=params, emit=[], sim=sample)
        trace = [dict(sample=i, before=r.get("before"), after=r["expect"])
                 for i, r in enumerate(rows, 1)]
        trace.append(dict(checked=len(rows), samples=len(rows), status="ok", engine="interpreter"))
        samples.append(((json.dumps(req)+"\n").encode(), trace))
    return samples


def measure(exe, pair, *, baseline=None):
    with TemporaryDirectory() as tmp:
        packets, paths, stats = {}, {}, {}
        for label in ORDERS[0]:
            path = Path(tmp) / label
            path.mkdir()
            paths[label] = path
            # With an older compiler, replay identical compatible inputs.
            packets[label] = prepare(path, pair, label if baseline is None else "explicit")
            stats[label] = {k: [] for k in (*PHASES, "peak_kib")}
        for order in ORDERS * 17:
            with ExitStack() as processes:
                for label in order:
                    tool = exe if baseline is None or label == "derived" else baseline
                    for phase in PHASES:
                        request, wanted = packets[label][int(phase == "change")]
                        start = perf_counter_ns()
                        if phase == "open":
                            proc = processes.enter_context(session(paths[label], tool, faults=False))
                        proc.stdin.write(request)
                        proc.stdin.flush()
                        if not select([proc.stdout], [], [], 10)[0]:
                            raise TimeoutError(phase)
                        line = proc.stdout.readline()
                        elapsed = perf_counter_ns() - start
                        reply = json.loads(line)
                        require(reply["ok"] and reply["trace"] == wanted, (label, phase))
                        require(reply["plan_reused"] == (phase == "repeat"), reply.keys())
                        rebuilt = 0 if phase == "repeat" else 2
                        if pair[0]["top"] == "UartTx" and phase in ("change", "restore"):
                            rebuilt = 1
                        require(len(reply["rebuilt"]) == rebuilt and len(reply["reused"]) == 2 - rebuilt,
                                (label, phase, reply["rebuilt"], reply["reused"]))
                        stats[label][phase].append(elapsed)
                    status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
                    peak = next(int(s.split()[1]) for s in status if s.startswith("VmHWM:"))
                    stats[label]["peak_kib"].append(peak)
    return stats


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit("usage: python3 -m experiments.constant_math.domains.measure NEW_XUMI [OLD_XUMI]")
    exe = Path(sys.argv[1]).resolve(strict=True)
    baseline = Path(sys.argv[2]).resolve(strict=True) if len(sys.argv) == 3 else None
    out = dict(affinity=sorted(os.sched_getaffinity(0)), initial_load=os.getloadavg()[0])
    out["uart"] = measure(exe, list(uart.cases())[:2], baseline=baseline)
    out["page"] = measure(exe, list(bank.cases())[-2:], baseline=baseline)
    out["final_load"] = os.getloadavg()[0]
    if baseline is not None:
        for key in ("uart", "page"):
            out[key]["candidate"] = out[key].pop("derived")
            out[key]["baseline"] = out[key].pop("explicit")
    print(json.dumps(out))
