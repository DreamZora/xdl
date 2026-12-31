"""Replay existing independent sizing and agent vectors on the Rust interpreter."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from ..agent_trials import cases as legacy
from ..syntax import verilog_probes as sizing
from .__main__ import invoke
from .oracle import Case, verify_trace


def check(compiler, case):
    run = invoke(compiler, case, False, checks=False)
    run.check_returncode()
    if run.stderr:
        raise ValueError(run.stderr)
    verify_trace(case, run.stdout, checks=False)
    return len(case.vectors)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    compiler = cli.parse_args().compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        source = Path(tmp) / "sizing.xum"
        source.write_text(sizing.SIZING)
        nested = sum(check(compiler, Case(source, "Sizing", {"W": width},
                                          tuple(sizing.vectors(width))))
                     for width in (1, 2, 8, 33, 65))
    previous = 0
    for task in legacy.TASKS:
        source = legacy.HERE / "answers" / f"{task}.1.xum"
        for width in legacy.WIDTHS:
            params = {} if width == 8 else {"W": width}
            case = Case(source, legacy.contract(task, width)[0], params,
                        tuple(legacy.vectors(task, width)))
            previous += check(compiler, case)
    if (nested, previous) != (190, 1188):
        raise ValueError(f"unexpected extra inventory: {nested}, {previous}")
    print(nested, "nested sizing samples,", previous, "prior draft samples passed")


if __name__ == "__main__":
    main()
