"""Interleave new-process and depth-changing v1 requests on a short lookup trace."""
import argparse
from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from .__main__ import HERE, trace
from .oracle import vectors


def launch(work, exe):
    return subprocess.Popen([exe, "--session-v1"], cwd=work, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)


def sample(server, start, payload, expected):
    server.stdin.write(payload)
    server.stdin.flush()
    line = server.stdout.readline()
    wait = (perf_counter_ns() - start) // 1000
    reply = json.loads(line)
    if (not reply["ok"] or reply["trace"] != expected or reply["rebuilt"] != ["lookup"]
            or reply["reused"] or reply["plan_reused"]):
        raise ValueError(str(reply)[:300])
    return wait, reply["artifacts"]["sv"]


def measure(work, exe, out):
    arms = ["plain", "typed"]
    payloads, expected = {}, {}
    for depth in (2, 4):
        rows = vectors(depth)[0][:128]
        path = work / f"d{depth}.jsonl"
        with path.open("w") as events:
            for pins, want in rows:
                print(json.dumps(dict(inputs=pins, expect=want)), file=events)
        expected[depth] = trace(rows)
        for arm in arms:
            src = f"{arm}.xum"
            (work / src).write_bytes((HERE / src).read_bytes())
            payloads[arm, depth] = json.dumps(dict(version=1, top=src, params={"D": depth},
                                                   events=path.name, emit=["sv"])) + "\n"
    with ExitStack() as stack:
        writer = csv.writer(stack.enter_context(out.open("w")), lineterminator="\n")
        writer.writerow(["round", "arm", "depth", "cold_us", "resident_us", "resident_peak_kib", "load"])
        servers = {}
        for i in range(102):
            depth = 2 if i % 2 else 4
            for arm in (arms if i % 4 in (0, 1) else arms[::-1]):
                payload = payloads[arm, depth]
                start = perf_counter_ns()
                with launch(work, exe) as process:
                    cold, sv = sample(process, start, payload, expected[depth])
                    process.stdin.close()
                    if process.wait(timeout=30) != 0:
                        raise ValueError("cold exit")
                start = perf_counter_ns()
                if not i:
                    servers[arm] = stack.enter_context(launch(work, exe))
                server = servers[arm]
                resident, other = sample(server, start, payload, expected[depth])
                if sv != other:
                    raise ValueError((arm, depth, "SV mismatch"))
                status = Path(f"/proc/{server.pid}/status").read_text()
                peak = next(line for line in status.splitlines() if line.startswith("VmHWM:"))
                writer.writerow([i, arm, depth, cold, resident, peak.split()[1], os.getloadavg()[0]])
        for server in servers.values():
            server.stdin.close()
            if server.wait(timeout=30) != 0:
                raise ValueError("resident exit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("samples", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        measure(Path(tmp), args.compiler.resolve(strict=True), args.samples)
