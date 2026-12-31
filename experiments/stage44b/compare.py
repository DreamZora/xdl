"""Compare the established designs byte for byte with a pre-fix Xumi binary."""

import argparse
from pathlib import Path
from subprocess import check_output

from ..syntax.suite import cases, corpus


def designs():
    for name, params, _ in cases(("next",)):
        args = [f"examples/{name}/next.xum"]
        for key, value in params.items():
            args.extend(("-P", f"{key}={value}"))
        yield args
    for d in (1, 3, 16):
        yield ["examples/storage/ram.xum", "-P", f"D={d}"]
    yield ["examples/hierarchy/Pair.xum", "--lib", "examples/hierarchy/Lane.xum",
           "--lib", "examples/counter/next.xum"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--compiler", required=True, type=Path)
    args = parser.parse_args()
    versions = (args.baseline.resolve(), args.compiler.resolve())
    if args.baseline.read_bytes() == args.compiler.read_bytes():
        raise ValueError("expected two builds")
    count = 0
    for design in designs():
        for fmt in ("ir", "signature", "netmap", "sv", "v", "rtlil", "gates"):
            old, new = (check_output([exe, *design, "--emit", fmt], cwd=corpus().parent, timeout=15)
                        for exe in versions)
            if not new or old != new:
                raise ValueError((design, fmt))
            count += 1
    if count != 280:
        raise ValueError(count)
    print(count, "identical outputs")


if __name__ == "__main__":
    main()
