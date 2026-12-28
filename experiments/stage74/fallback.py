"""Check exact and noncanonical maps, stale artifacts and diagnostic cost."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..stage7d.measure import digest
from ..stage74systems import build
from . import order
from .report import percentiles, require

CHECKS = dict(canonical=None, whitespace=None, stale="E_STALE_MAP",
              duplicate="duplicate key", depth="recursion limit", truncated="invalid JSON",
              options="E_STALE_MAP", wrong_file="E_STALE_RTL", wrong_kind="require --emit netmap",
              sim="--sim-rtl does not apply to netmap")


def mutations(work, cmd):
    for item in ("netmap", "gates", "map"):
        subprocess.run([*cmd, "--emit", item, "-o", item], cwd=work, check=True, timeout=30)
    saved = (work / "netmap").read_bytes()
    marker = b'"source_comments": true'
    require(saved.count(marker) == 1, "missing options")
    require(saved.startswith(b'{\n  "definitions": {'), "canonical shape changed")
    (work / "wrong").write_bytes((work / "gates").read_bytes()[:-1])
    deep = b'['*128 + b'1' + b']'*128
    return dict(canonical=saved, whitespace=saved+b' ', stale=saved.replace(marker, marker[:-4]+b'false'),
                duplicate=saved[:-2]+b', "format":"xdl-netmap-v1"}\n',
                depth=saved[:-2]+b', "extra":'+deep+b'}\n', truncated=saved[:-6],
                options=saved, wrong_file=saved, wrong_kind=(work / "map").read_bytes(), sim=saved)


def verify(work, name, cmd, files):
    flags = ["--verify-map", "saved", "--verify-gates", "wrong" if name == "wrong_file" else "gates"]
    if name == "options":
        flags.append("--no-source-comments")
    if name == "sim":
        flags.append("--sim-rtl")
    args = ["/usr/bin/time", "-f", "%M", "-o", "rss", *cmd, *flags]
    t = perf_counter_ns()
    proc = subprocess.run(args, cwd=work, capture_output=True, timeout=60)
    elapsed = perf_counter_ns() - t
    peak = int((work / "rss").read_text().splitlines()[-1])
    if error := CHECKS[name]:
        require(proc.returncode == 1 and not proc.stdout and error.encode() in proc.stderr,
                f"{name}: expected {error} {proc.stderr[:500]}")
    else:
        report = json.loads(proc.stdout)
        require(not proc.returncode and not proc.stderr and report.get("ok") is True
                and report["verified"] == ["map", "gates"], f"{name}: invalid result")
    outcome = dict(code=proc.returncode, stdout=sha256(proc.stdout).hexdigest(),
                   stderr=sha256(proc.stderr).hexdigest())
    require(outcome == files.setdefault("outcome", outcome), f"{name}: changed response")
    return [elapsed, peak]


def collect(directory, base, test):
    case = build(directory, base)["ram"]
    opts = [case["top"], "--image", "DATA=" + case["images"]["DATA"]]
    result = {}
    for i, (name, data) in enumerate(mutations(directory, [base, *opts]).items()):
        (directory / "saved").write_bytes(data)
        row = result[name] = dict(size=len(data), sha256=sha256(data).hexdigest(), runs=[])
        for r in range(1, 8 if i < 3 else 2):
            for label in order(i, r):
                cmd = [test if label == "test" else base, *opts]
                row["runs"].append([r, label, *verify(directory, name, cmd, row)])
        row["ns"] = {k: percentiles([t for _, key, t, _ in row["runs"] if key == k])
                     for k in ("base", "test", "repeat")}
        print(name, row["ns"], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    base, test = args.compiler.resolve(), args.candidate.resolve()
    result = dict(cpu=args.cpu, base=digest(base), test=digest(test))
    with TemporaryDirectory() as tmp:
        result["cases"] = collect(Path(tmp), base, test)
    require((result["base"], result["test"]) == (digest(base), digest(test)), "binary changed")
    with args.out.open("x") as f:
        print(json.dumps(result, indent=2), file=f)


if __name__ == "__main__":
    main()
