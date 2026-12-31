"""Prove the known-input narrowing contract on both sides of former limits."""

import argparse
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report

ROOT = Path(__file__).resolve().parents[3]
SOURCE = Path(__file__).with_name("Limit.xum")
REPORT = SOURCE.with_name("proofs.json")
POINTS = [(w, n) for w in range(1, 14) for n in range(1, w + 1)] + [
    (16, 8), (26, 8), (27, 8), (32, 16), (64, 1), (64, 32), (65, 64),
    (129, 128), (129, 8), (257, 257), (257, 129)]
VERIFIED = {(9, 8), (13, 8)}


def oracle(width, n):
    # Compare complete signed values before slicing, independently of the
    # implementation's test for redundant leading sign bits.
    lower = 1 << (n - 1)
    upper = lower - 1
    return f"""module Check(input [{width-1}:0] value, output bad);
    wire [{n-1}:0] low_bits, limited;
    wire clipped;
    Limit dut(.value(value), .low_bits(low_bits), .limited(limited), .clipped(clipped));
    wire below = $signed(value) < $signed({width}'d{(1 << width) - lower});
    wire above = $signed(value) > $signed({width}'d{upper});
    wire [{n-1}:0] expected = below ? {n}'d{lower} : above ? {n}'d{upper} : value[{n-1}:0];
    assign bad = (low_bits != value[{n-1}:0]) || (limited != expected)
               || (clipped != (below || above));
endmodule
"""


def execute(work, *args):
    return subprocess.run(args, cwd=work, capture_output=True, text=True, timeout=40)


def compile_point(work, compiler, width, n, target="v"):
    return execute(work, compiler, SOURCE, "--library-root", ROOT / "stdlib",
                   "-P", f"W={width}", "-P", f"N={n}", "--emit", target)


def prove(work, compiler, width, n):
    output = compile_point(work, compiler, width, n)
    notice = (width, n) not in VERIFIED
    if output.returncode or len(output.stderr.splitlines()) != int(notice):
        raise ValueError((width, n, output.stderr))
    if notice and not all(piece in output.stderr for piece in (
            "NOTICE N_UNVERIFIED_PARAMS:", "std.numeric.narrow", "Limit.narrow",
            f'"W": {width}', f'"N": {n}')):
        raise ValueError(output.stderr)
    (work / "test.v").write_text(output.stdout + "\n" + oracle(width, n))
    prep = "read_verilog test.v; prep -flatten -top Check; check -assert; "
    job = execute(work, "yosys", "-p", prep + "sat -verify -prove bad 0")
    if job.returncode or "no model found: SUCCESS" not in job.stdout:
        raise ValueError((width, n, job.stderr, job.stdout[-600:]))
    # Deliberately wire the wrapping output to the saturated port. A proof
    # that failed merely due to a tool error would not produce this witness.
    if (width, n) == (26, 8):
        fault = oracle(width, n).replace("limited != expected", "low_bits != expected")
        (work / "test.v").write_text(output.stdout + "\n" + fault)
        bad = execute(work, "yosys", "-p", prep + "sat -set value 4096 -prove bad 0")
        if bad.returncode or "model found: FAIL" not in bad.stdout:
            raise ValueError("wrong output was not detected for +4096")
    return [width, n, notice]


def run(compiler):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        points = [prove(work, compiler, *pair) for pair in POINTS]
        rejects = []
        for w, n, reason in [(0, 1, "E_PARAM"), (8, 0, "E_PARAM"), (7, 8, "E_CONSTRAINT")]:
            job = compile_point(work, compiler, w, n)
            if not job.returncode or reason not in job.stderr or job.stdout or "NOTICE" in job.stderr:
                raise ValueError((w, n, job.stderr))
            rejects.append([w, n, reason])
        return dict(proved=points, rejected=rejects, wrong_output_detected_at=4096)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    parser.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = parser.parse_args()
    report = run(args.compiler.resolve())
    if args.write:
        save_report(args.write, json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
    elif report != json.loads(REPORT.read_text()):
        raise ValueError("proof inventory differs")
    print(f"{len(POINTS)} signed-limit proofs, 3 required errors, 1 caught mutation")


if __name__ == "__main__":
    main()
