"""Challenge the pin monitor and real firmware without changing the exported DUT."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from ...syntax.verify_rtl import run
from ..generate import materialize
from .pins import BIT, STEPS, inspect, testbench


def execute(work, bench):
    (work/"tb.v").write_text(bench)
    run(work, "iverilog", "-g2001", "-s", "tb", "-o", "sim", "input.v", "tb.v")
    return run(work, "vvp", "sim", timeout=90)


def reject(actual, expected):
    try:
        inspect(actual)
    except ValueError as exc:
        if not str(exc).startswith(expected):
            raise
        return dict(error=str(exc), trace_sha256=sha256(actual.encode()).hexdigest())
    raise ValueError(f"accepted a damaged trace, expected {expected}")


def negative(compiler):
    with TemporaryDirectory(prefix="r8-external-") as tmp:
        work = Path(tmp)
        command = [compiler, *materialize(work, mode="handoff", div=25, debug=False)]
        success(invoke(work, command, "--emit", "v", "-o", "input.v"))
        signature = digest(work/"input.v")
        bench = testbench()
        good = execute(work, bench)
        events = inspect(good)
        normal = good.splitlines()
        # The GPIO write still reaches the outputs, but firmware sees low.
        grounded = execute(work, bench.replace("gpio_o & gpio_oe", "1'b0"))
        effect = grounded.splitlines()
        bad = next((i for i, row in enumerate(effect) if row[-1] == "1"), None)
        if (bad is None or not events["gpio"][1] < bad < events["starts"][0]
                or effect[:bad] != normal[:bad] or effect[bad:-1] != ["100001"] * (STEPS+1-bad)):
            raise ValueError("expected the firmware failure signature after a wrong GPIO readback")
        gpio = reject(grounded, f"event {bad} fault:")
        # Mask the entire middle frame on the receiver, leaving transmission,
        # queue service, firmware completion and every other pin unchanged.
        _, start, following = events["starts"]
        stop = start+10*BIT
        expression = f"(rst_n && step >= {start} && step < {stop}) ? 1'b1 : uart_tx"
        dropped = execute(work, bench.replace("{uart_tx,", "{("+expression+"),"))
        expected = normal[:start] + ["1"+r[1:] for r in normal[start:stop]] + normal[stop:]
        if dropped.splitlines() != expected:
            raise ValueError("unexpected change outside the masked frame")
        # Bit 1 distinguishes the received LF from '8', after start and bit 0.
        serial = reject(dropped, f"event {following+2*BIT} uart_tx: expected 0, got 1")
        if digest(work/"input.v") != signature:
            raise ValueError("modified DUT during fault replay")
        return dict(compiler=digest(compiler), verilog=signature, iverilog=version("iverilog", "-V"),
                    vvp=version("vvp", "-V"), reference=events, gpio_low=gpio, lost_frame=serial)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    if args.json and args.json.resolve() == compiler:
        cli.error("choose a separate report file")
    report = negative(compiler)
    print(report["gpio_low"]["error"])
    print(report["lost_frame"]["error"])
    if args.json:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")


if __name__ == "__main__":
    main()
