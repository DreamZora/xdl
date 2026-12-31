"""Replay the public oracle via the Xumi interpreter, including simultaneous edges."""

import json
import os
from pathlib import Path
import subprocess

from ..spec import ARB, ARRAY, BUS, FIFO, IDS, MAC, cases


BASE = Path("target/stage94/xumi")


def design(key):
    if key in FIFO:
        w, d, replace = FIFO[key]
        return "fifo", dict(W=w, D=d, POLICY=1 + replace)
    if key in MAC:
        w, shift, latency = MAC[key]
        return "mac", dict(W=w, S=shift, L=latency)
    if key in ARB:
        return "arb", dict(N=ARB[key])
    if key in ARRAY:
        r, c = ARRAY[key]
        return "array", dict(R=r, C=c)
    if key in BUS:
        b, n = BUS[key]
        return "bus", dict(B=b, N=n)
    if key == "cdc":
        return "cdc", {}
    raise KeyError(key)


def verify(key, index, phase, actual, expected):
    if actual != expected:
        for pin, value in expected.items():
            if actual is None or actual.get(pin) != value:
                got = actual.get(pin) if actual else None
                raise ValueError(f"{key} step={index} {phase}.{pin} expected={value} actual={got}")
        raise ValueError(f"{key} step={index} extra pins in {phase}: {actual}")


def check(key):
    name, params = design(key)
    cmd = [os.environ.get("XUMI94", BASE / "target/release/xdl"), Path(__file__).with_name(name + ".xum"),
           "--library-root", BASE / "stdlib"]
    for param, value in params.items():
        cmd.extend(["-P", f"{param}={value}"])
    cmd.extend(["--events" if key == "cdc" else "--sim", "-"])
    vectors = list(cases(key))
    rows = []
    for inputs, _, _ in vectors:
        if key == "cdc":
            # Sample both outputs after reset changes, then apply both clocks at once.
            rows.append(json.dumps({"inputs": dict(inputs, clk_src=0, clk_dst=0)}))
        rows.append(json.dumps({"inputs": inputs}))
    proc = subprocess.run(cmd, text=True, input="\n".join(rows) + "\n", stdout=subprocess.PIPE,
                          check=True, timeout=90)
    trace = [json.loads(line) for line in proc.stdout.splitlines()]
    summary = trace.pop()
    count = "events" if key == "cdc" else "samples"
    if (summary["status"] != "ok" or summary["engine"] != "interpreter"
            or summary[count] != len(rows) or len(trace) != len(rows)):
        raise ValueError(f"{key} incomplete trace: {summary}")
    for i, (_, before, after) in enumerate(vectors):
        if key == "cdc":
            verify(key, i, "pre", trace[2 * i]["after"], before)
            result = trace[2 * i + 1]
        else:
            result = trace[i]
            if before is not None and key not in ARRAY:
                verify(key, i, "pre", result["before"], before)
        verify(key, i, "post", result["after"], after)
    return {"steps": len(vectors), count: len(trace)}


if __name__ == "__main__":
    for key in IDS:
        print(key, check(key), flush=True)
