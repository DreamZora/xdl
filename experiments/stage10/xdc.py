"""Stage 10b. Independently verify XDC Tcl arguments. No vendor timing claims."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
from tempfile import mkdtemp

from ..stage7d.measure import digest
from ..syntax.verify_rtl import run
from . import ROOT
from .build import prepare

PROBE = Path(__file__).with_name("read_xdc.tcl")
ARCHIVE = Path(__file__).with_name("xdc_evidence")


def expected(period):
    """Board contract, independent of the constraint emitter and the SDC files."""
    calls = [("clock", "clk", str(period), "0", f"{period/2:g}", "port:clk")]
    for name in ("lhs", "rhs", "sum"):
        output = name == "sum"
        for bit in range(5 if output else 4):
            for side, value in zip(("-min", "-max"), ("-0.05", "0.15") if output else ("0.1", "0.2")):
                calls.append(("output" if output else "input", "clock:clk", side, value,
                              f"port:{name}[{bit}]"))
    return calls


def check(path, period):
    result = run(path.parent, "tclsh", str(PROBE), path.name)
    actual = [tuple(row.split("\t")) for row in result.splitlines()]
    board = expected(period)
    if not actual or actual[0] != board[0] or Counter(actual) != Counter(board):
        raise ValueError(f"wrong XDC arguments, missing {Counter(board)-Counter(actual)}")


def verify(path, period):
    check(path, period)
    text = path.read_text()
    variants = {
        "wrong_bit": text.replace("sum[4]", "sum[3]", 1),
        "wrong_sign": text.replace("-0.05", "0.05", 1),
        "wrong_clock": text.replace("[get_clocks {clk}]", "clk", 1),
        "direction": text.replace("set_input_delay", "set_output_delay", 1),
        "waveform": text.replace("-waveform {0 ", "-waveform {0.1 ", 1),
        "missing_max": "\n".join(text.splitlines()[:-1])+"\n",
    }
    for name, data in variants.items():
        altered = path.with_name(f"{path.stem}-{name}.xdc")
        altered.write_text(data)
        try:
            check(altered, period)
        except ValueError as exc:
            if "wrong XDC arguments" in str(exc):
                continue
            raise
        raise ValueError(f"accepted {name}")
    return dict(sha256=digest(path), period_ns=period, clock_count=1, delay_count=26,
                rejected=sorted(variants))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT/"target/release/xumi")
    cli.add_argument("--out", type=Path, default=ROOT/"target/stage10")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=args.out.resolve(), prefix="xdc-"))
    work, _, inputs, _ = prepare(root/"project", args.compiler.resolve(strict=True))
    records = {}
    for name, period in (("base", 10), ("tight", 1)):
        xdc = root/f"{name}.xdc"
        shutil.copyfile(work/xdc.name, xdc)
        records[name] = verify(xdc, period)
        if args.compare and xdc.read_bytes() != (ARCHIVE/xdc.name).read_bytes():
            raise ValueError(f"archived {name} XDC changed")
    status = dict(stage="text", schema=1, vendor_coverage="unverified",
                  vivado="not_run" if shutil.which("vivado") else "not_found",
                  inputs=inputs["sha256"], tcl_probe=digest(PROBE), cases=records)
    (root/"report.json").write_text(json.dumps(status, sort_keys=True, indent=2)+"\n")
    if args.compare and status != json.loads((ARCHIVE/"report.json").read_bytes()):
        raise ValueError("different input or XDC text observations")
    print("Text checks passed for 2 clocks in separate scenes, 52 delays and 12 mutations.")
    print(f"Vivado: {status['vivado']}. Vendor coverage unverified. Results: {root}")


if __name__ == "__main__":
    main()
