"""Measure path storage on a wide shared cone and check actual fault routes."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory


def design(work, n):
    ports = [f"in d{i}:bit" for i in range(n)] + [f"out q{i}:bit" for i in range(n)]
    chain = [f"let a{i} = d{i}" + (f" ^ a{i-1}" if i else "") for i in range(n)]
    drives = [f"drive q{i} = a{n-1}" for i in range(n)]
    (work / "Leaf.xum").write_text("\n".join(
        [f"module Leaf({', '.join(ports)}){{", *chain, *drives, "}"]))
    inputs = ", ".join(f"d{i}=x" for i in range(n))
    return f"module Top(in x:bit,out y:bit){{let z=u.q0 inst u=Leaf({inputs}) drive y=z}}"


def check(work, compiler, top, n):
    command = [compiler, "Top.xum", "--lib", "Leaf.xum"]
    for i in (0, n // 2, n - 1):
        (work / "Top.xum").write_text(top.replace(f"d{i}=x", f"d{i}=u.q{n-1}"))
        result = subprocess.run(command, cwd=work, capture_output=True, timeout=30, text=True)
        path = re.findall(r"Top\.u\.a(\d+) ", result.stderr)
        if (result.returncode != 1 or result.stdout or "E_COMB_LOOP:" not in result.stderr
                or f"Top.u.d{i} " not in result.stderr or f"Top.u.q{n-1} " not in result.stderr
                or list(map(int, path)) != list(range(n-1, i-1, -1))):
            raise ValueError(f"wrong route to d{i}: {result.stderr}")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", required=True, type=Path)
    cli.add_argument("--baseline", type=Path)
    args = cli.parse_args()
    binaries = [p.resolve(strict=True) for p in (args.baseline, args.compiler) if p]
    results = [{"compiler": sha256(p.read_bytes()).hexdigest(), "peak_kib": {}} for p in binaries]
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        for n in (32, 64, 128):
            top = design(work, n)
            (work / "Top.xum").write_text(top)
            expected = None
            for r in range(7):
                indices = list(range(len(binaries)))
                for j in (indices if r % 2 == 0 else reversed(indices)):
                    output = subprocess.check_output(
                        ["/usr/bin/time", "-o", "peak", "-f", "%M", binaries[j], "Top.xum",
                         "--lib", "Leaf.xum"], cwd=work, timeout=30)
                    if not output or (expected is not None and output != expected):
                        raise ValueError(f"changed RTL at width {n}")
                    expected = output
                    results[j]["peak_kib"].setdefault(n, []).append(int((work / "peak").read_text()))
            for compiler in binaries:
                check(work, compiler, top, n)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
