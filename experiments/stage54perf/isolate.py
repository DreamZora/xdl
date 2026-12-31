"""Separate root lookup from argument decoding on identical failing editor requests."""
import argparse
from hashlib import sha256
from itertools import permutations
import json
import os
from pathlib import Path
from statistics import median
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from xumi_tools.project import digest
from .fixture import LIBS, line, requests, require, sources
from .probe import ENV

MODES = ("exact", "roots", "override")


def errors(compiler, cwd, batches):
    leaf = sources(cwd, True)
    _, exact = requests("exact", leaf)
    _, roots = requests("roots", leaf)
    payloads = dict(exact=line(exact["error"]), roots=line(roots["error"]),
                    override=line(dict(roots["error"], libraries=LIBS)))
    raw = None
    with subprocess.Popen([compiler, "--session-v1"], cwd=cwd, env=ENV, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        def request(payload):
            proc.stdin.write(payload)
            proc.stdin.flush()
            return proc.stdout.readline()

        require(json.loads(request(line(exact["prime"])))["ok"], "prime")
        for mode in MODES:
            result = request(payloads[mode])
            require(json.loads(result)["diagnostic"]["code"] == "E_NAME", result)
            require(raw is None or raw == result, "diagnostic changed")
            raw = result
        for order in list(permutations(MODES))*2:
            batch = {}
            for mode in order:
                payload = payloads[mode]
                elapsed = []
                for _ in range(8):
                    start = perf_counter_ns()
                    result = request(payload)
                    elapsed.append(perf_counter_ns()-start)
                    require(result == raw, "diagnostic changed")
                batch[mode] = elapsed
            batches.append(batch)
        restored = json.loads(request(line(exact["prime"])))
        require(restored["ok"] and restored["plan_reused"] and not restored["rebuilt"], "recovery")
        proc.stdin.close()
        require(proc.wait(timeout=10) == 1 and not proc.stderr.read(), "unexpected exit")
    return sha256(raw).hexdigest()


def summarize(batches):
    return {mode: median(median(batch[mode]) for batch in batches) / 1000 for mode in MODES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--cpu", type=int, default=min(os.sched_getaffinity(0)))
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    os.sched_setaffinity(0, {args.cpu})
    data = dict(compiler=digest(compiler), cpu=args.cpu, load=os.getloadavg(), batches=[])
    with TemporaryDirectory() as tmp:
        data["diagnostic"] = errors(compiler, Path(tmp).resolve(), data["batches"])
    data["us"] = summarize(data["batches"])
    print(json.dumps(data))


if __name__ == "__main__":
    main()
