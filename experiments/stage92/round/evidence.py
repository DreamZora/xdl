"""Independent two-state proofs and compulsory rejection/first-failure tests."""

import subprocess

from experiments.stage5.runner import edit
from experiments.stage6a.oracle import vectors_text
from experiments.stage78lang.replay import call, require
from experiments.stage91.projects.__main__ import measure, yosys

from . import HERE, quant
from .precision import POINTS, expected_notices
from .projects import execute, setup


def proof(w, f, n):
    """Unsigned magnitude reference, round before applying the signed limits."""
    r, half, bound = w - f + 1, 1 << (f - 1), 1 << (n - 1)
    return f"""
module Check(input [{w-1}:0] bits, output bad);
    wire [{r-1}:0] result;
    wire [{n-1}:0] limited;
    wire inexact, clipped;
    Pair dut(.data_in(bits), .rounded(result), .inexact(inexact), .limited(limited),
             .clipped(clipped));

    wire neg = bits[{w-1}];
    wire [{w-1}:0] magnitude = neg ? -bits : bits;
    wire [{r-1}:0] integral = magnitude >> {f};
    wire [{f-1}:0] rest = magnitude;
    wire increment = rest > {f}'d{half} || (rest == {f}'d{half} && integral[0]);
    wire [{r-1}:0] nearest = integral + increment;
    wire [{r-1}:0] expected = neg ? -nearest : nearest;
    wire [{r-1}:0] bound = neg ? {r}'d{bound} : {r}'d{bound-1};
    wire [{n-1}:0] sat = nearest > bound ? (neg ? -bound : bound) : expected;
    assign bad = result != expected || inexact != (rest != 0)
                 || limited != sat || clipped != (nearest > bound);
endmodule
"""


def prove(work, exe, root):
    tested = []
    for w, f, n in POINTS:
        notices = expected_notices(w, f, n)
        cmd = [exe, HERE / "Pair.xdl", "--library-root", root, "-P", f"W={w}", "-P", f"F={f}",
               "-P", f"N={n}"]
        dut = execute(work, cmd, "--emit", "v", notices=notices)
        (work / "proof.v").write_text(dut + proof(w, f, n))
        log = yosys(work, "read_verilog proof.v; prep -flatten -top Check; check -assert; "
                          "sat -verify -prove bad 0 Check")
        require("SAT proof finished - no model found: SUCCESS!" in log, log[-500:])
        tested.append([w, f, n])
    costs = {}
    for tag in ("original", "narrow", "manual", "library"):
        (work / "Quant.xdl").write_text(quant(tag))
        flags = [] if tag == "original" else ["--library-root", root]
        notices = ["std.numeric.XNarrow"] if flags else []
        text = execute(work, [exe, "Quant.xdl", *flags], "--emit", "v", notices=notices)
        (work / f"{tag}.v").write_text(text)
        costs[tag] = measure(work, tag, "Quant", combinational=True)
    return dict(pair=tested, Quant=costs)


def errors(work, exe, root):
    module = root / "std/XRoundEven.xdl"
    bad = {}
    for p, diagnostic in (
        ("W=0", "3:19: E_PARAM: expected positive W, got 0"),
        ("F=0", "3:32: E_PARAM: expected positive F, got 0"),
        ("F=10", "5:3: E_CONSTRAINT: F < W failed (10 < 10)"),
        ("F=13", "5:3: E_CONSTRAINT: F < W failed (13 < 10)"),
    ):
        msg = call(work, exe, module, "-P", p, "--emit", "v", fails=True)
        require(msg.startswith(str(module) + ":" + diagnostic), msg)
        bad[p] = msg.removeprefix(str(module.parent) + "/")
    # Remove the extra carry bit in the consumer. No implicit width conversion.
    (work / "Pair.xdl").write_text(edit((HERE / "Pair.xdl").read_text(),
                                        "W - F + 1], out inexact", "W - F], out inexact"))
    msg = call(work, exe, "Pair.xdl", "--library-root", root, "--emit", "ir", fails=True)
    require(msg.startswith("Pair.xdl:9:27: E_TYPE: expected Uint(7), got Uint(8)"), msg)
    bad["carry"] = msg
    return bad


def inject(work, exe, root):
    results = {}
    for name, fn, before, after, location, sample, pin, expected, actual in (
        ("Conv", "Quant", "let rounded = quant.rounded",
         "let rounded = cat(bit_at(scaled, 33), slice(scaled, 33, 8))",
         "54:32", 424, "out_value", 31, 30),
        ("Conv", "Quant", "drive q = limit.saturated", "drive q = limit.low_bits",
         "54:32", 144, "out_value", 127, 66),
        ("MeterTx", "MeterTx", "let divisor = slice(estimate.rounded, 6, 0)",
         "let divisor = cat(z, slice(span, 8, 3))", "44:26", 23, "interval", 4, 3),
        ("MeterTx", "MeterTx", "let lost = estimate.inexact", "let lost = !estimate.inexact",
         "45:25", 3, "inexact", 1, 0),
    ):
        folder = work / f"{name}-{sample}"
        folder.mkdir()
        case = setup(folder, name, "library")
        file = folder / f"{fn}.xdl"
        file.write_text(edit(file.read_text(), before, after))
        command = [exe, name + ".xdl", "--library-root", root]
        for path in sorted(folder.glob("*.xdl")):
            if path.stem != name:
                command.extend(["--lib", path.name])
        (folder / "vectors.jsonl").write_text(vectors_text(case))
        proc = subprocess.run([*command, "--sim", "vectors.jsonl", "--batch-size", "64"],
                              cwd=folder, capture_output=True, text=True, timeout=60)
        fault = (f"{name}.xdl:{location}: E_MISMATCH: sample {sample} phase=after signal={pin} "
                 f"expected={expected} actual={actual}")
        require(proc.returncode == 1 and proc.stderr.startswith(fault + " inputs=")
                and case.rows[sample - 1][1][pin] == expected, proc.stderr[:500])
        results[after] = proc.stderr.strip()
    return results
