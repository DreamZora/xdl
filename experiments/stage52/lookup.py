"""Interleave fresh-process signature checks for many module-local type annotations."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from subprocess import check_output
from tempfile import TemporaryDirectory
from time import perf_counter_ns


def source(n):
    declarations = "".join(f"enum Kind{i} {{ A, B }}\n" for i in range(n))
    bindings = "".join(f"let x{i}:T = a\n" for i in range(2*n))
    return ("module Repeated(in a:T, out q:T) {\n" + declarations +
            "struct T {v:bit}\n" + bindings + f"drive q=x{2*n-1}\n}}\n")


def run(root, programs, n):
    (root / "repeated.xum").write_text(source(n))
    expected = None
    rows = []
    for i in range(14):
        row = {}
        for key in (list(programs)[::-1] if i % 2 else list(programs)):
            start = perf_counter_ns()
            response = check_output([programs[key], "repeated.xum", "--emit", "signature"],
                                    cwd=root, timeout=30)
            row[key] = perf_counter_ns() - start
            if expected is None:
                expected = response
            elif expected != response:
                raise ValueError("different signature")
        if i >= 2:
            rows.append(row)
    return dict(declarations=n+1, bindings=2*n, signature=sha256(expected).hexdigest(),
                median_ns={key: median(row[key] for row in rows) for key in programs}, pairs_ns=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    programs = {k: v.resolve(strict=True) for k, v in vars(parser.parse_args()).items()}
    with TemporaryDirectory() as work:
        data = [run(Path(work), programs, n) for n in (30, 300, 3000)]
    print(json.dumps(dict(binaries={key: sha256(p.read_bytes()).hexdigest()
                                   for key, p in programs.items()}, results=data), indent=2))


if __name__ == "__main__":
    main()
