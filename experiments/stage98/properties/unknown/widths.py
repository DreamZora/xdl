"""Extend the combinational LUT replay to the complete stage-92 width set."""

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang.replay import bench, call, require
from experiments.stage92.mask import WIDTHS, expected, words
from experiments.stage92.mask.replay import FORMATS, simulate
from . import ARCHIVE, HERE, ROOT, STDLIB

REPORT = ARCHIVE.with_name("widths.json")


def sweep(work, exe, width):
    rows = [(pins, expected(*pins)) for pins in words(width)]
    inputs = dict(prior=width, replacement=width, mask=width)
    outputs = dict(merged=width, changed=1)
    (work / "bench.v").write_text(bench(inputs, outputs, "Unit", len(rows)))
    (work / "rows.txt").write_text("".join("".join(pins) + "\n" for pins, _ in rows))
    reports = {}
    for fmt, read in FORMATS.items():
        cmd = [exe, HERE / "Unit.xum", "--library-root", STDLIB, "-P", f"W={width}", "--emit", fmt]
        result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, check=True, timeout=120)
        notices = result.stderr.splitlines()
        require(len(notices) == int(width not in (8, 32)) and all(
            "NOTICE N_UNVERIFIED_PARAMS: std.bits.mask_merge " in line for line in notices), notices)
        (work / "dut").write_text(result.stdout)
        call(work, "yosys", "-qp", f"{read} dut; hierarchy -check -top Unit; proc; "
             "synth -flatten -noabc; abc -lut 4; clean; check -assert; write_verilog -noattr lut.v; "
             "lut2mux; check -assert; write_verilog -noattr replay.v")
        losses = dict(merged=0, changed=0)
        for src in ("lut.v", "replay.v"):
            raw = simulate(work, src, "Unit")
            for event, ((pins, ideal), line) in enumerate(zip(rows, raw, strict=True), 1):
                for (name, bits), got in zip(ideal.items(), line.split(), strict=True):
                    if got == bits:
                        continue
                    require(src == "lut.v" and "x" in "".join(pins) and
                            all(a == b or b == "x" for a, b in zip(bits, got, strict=True)),
                            (width, fmt, src, event, name, pins, bits, got))
                    losses[name] += 1
        reports[fmt] = losses
    require(all(item == reports["v"] for item in reports.values()), reports)
    return dict(samples=len(rows), lost=reports["v"], replay_errors=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    exe = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        counts = {str(w): sweep(Path(tmp), exe, w) for w in WIDTHS}
    report = dict(formats=list(FORMATS), per_format=counts)
    if args.compare:
        require(json.loads(REPORT.read_text()) == report, "LUT selection losses differ from archive")
    else:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
