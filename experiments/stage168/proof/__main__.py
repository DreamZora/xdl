"""Prove each emitted arbiter and application with a reset and induction pair."""

import argparse
import json
from pathlib import Path
import re
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from experiments.stage78lang import require

HERE = Path(__file__).resolve().parent
STAGE = HERE.parent
CASES = ((1, 1), (2, 4), (3, 65), (5, 8), (8, 8), (17, 4))
READ = {"v": "read_verilog", "sv": "read_verilog -sv",
        "rtlil": "read_rtlil", "gates": "read_rtlil"}


def run(work, *cmd):
    result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=120)
    require(not result.returncode and not result.stderr,
            (cmd, result.returncode, result.stderr, result.stdout[-1600:]))
    return result.stdout


def script(top, n, w, fmt, mutant):
    reg = "saved" if top == "writeback" else "partial"
    mode = "-DWRITEBACK" if top == "writeback" else ""
    # Add observer ports without disconnecting any actual next-state logic.
    load = f"""{READ[fmt]} candidate.{fmt}
hierarchy -check -top {top}
proc
flatten
cd {top}
rename -output merge.cursor seen_cursor
rename -output merge.locked seen_lock
rename -output {reg} seen_state
cd ..
rename {top} candidate
{READ[fmt]} plain.{fmt}
cd {top}
rename -output owner seen_owner
rename -output priority_mask seen_mask
rename -output {reg} seen_state
cd ..
rename {top} handwritten
read_verilog -sv {mode} check.sv
chparam -set N {n} -set W {w} check
prep -top check -flatten
check -assert
scc -expect 0
write_json circuit.json
"""
    sat = "sat -timeout 45 -set-def-inputs -set-init-def"
    prove = "-prove related 1 -prove correct 1"
    if mutant:
        # Lanes 0 and 1 both request. Lane 0 sends a non-tail and must stay selected.
        return load + f"""{sat} -seq 3 -set-at 1 rst 1 -set-at 2 rst 0 -set-at 3 rst 0 \\
    -set valid 3 -set last 0 -set take 1 -prove-skip 2 {prove} -falsify -show-outputs
"""
    return load + f"""{sat} -seq 2 -set-at 1 rst 1 -prove-skip 1 {prove} -verify
{sat} -seq 2 -set-at 1 related 1 {prove} -verify
"""


def check_clock(work):
    # sat -seq advances all state together, so check that there really is only
    # one clock and one edge in the actual circuit being checked.
    unit = json.loads((work / "circuit.json").read_bytes())["modules"]["check"]
    clock = unit["ports"]["clk"]["bits"]
    for name, cell in unit["cells"].items():
        kind = cell["type"]
        if "DFF" in kind.upper():
            if kind.startswith("$_"):
                rising = kind.startswith(("$_DFF_P", "$_SDFF_P"))
                pin = "C"
            else:
                rising = int(cell["parameters"]["CLK_POLARITY"], 2) == 1
                pin = "CLK"
            require(rising and cell["connections"][pin] == clock, (name, "wrong clock"))


def witness(output):
    require(output.count("SAT proof finished - model found: FAIL!") == 1, output[-1600:])
    trace = []
    for step in (2, 3):
        pins = re.findall(rf"^\s*{step}\s+\\(\w+)\s+(\d+)", output, re.MULTILINE)
        values = {k: int(v) for k, v in pins}
        require(values == dict(grant=step - 1, hand_grant=1, expected_grant=1, correct=0,
                               related=int(step == 2), tail=0, final_item=1, hand_final=0), values)
        trace.append(dict(step=step, **values))
    return trace


def prove(work, compiler, root, top, n, w, fmt, *, mutant=False):
    copyfile(HERE / "check.sv", work / "check.sv")
    candidate = STAGE / f"{top}.xum"
    source = candidate.read_text()
    if (root / "std/stream.xum").is_file():
        require(source.count("import trial.packet") == 1, "changed import")
        source = source.replace("import trial.packet", "import std.stream as packet")
    if mutant:
        require(source.count("last = last") == 1, "changed mutation site")
        source = source.replace("last = last", "last = valid")
    candidate = work / f"{top}.xum"
    candidate.write_text(source)
    options = ("-P", f"N={n}", "-P", f"W={w}", "--emit", fmt)
    run(work, compiler, candidate, "--library-root", root, *options, "-o", f"candidate.{fmt}")
    run(work, compiler, STAGE / "plain" / f"{top}.xum", *options, "-o", f"plain.{fmt}")
    (work / "prove.ys").write_text(script(top, n, w, fmt, mutant))
    output = run(work, "yosys", "-QT", "-s", "prove.ys")
    check_clock(work)
    if mutant:
        return witness(output)
    require(output.count("SAT proof finished - no model found: SUCCESS!") == 2, output[-1600:])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("--library-root", type=Path, default=STAGE / "lib")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    root = args.library_root.resolve(strict=True)
    proofs, faults = [], {}
    for top in ("frame", "writeback"):
        for n, w in CASES:
            passed = []
            for fmt in READ:
                with TemporaryDirectory() as temp:
                    prove(Path(temp), compiler, root, top, n, w, fmt)
                    passed.append(fmt)
            proofs.append(dict(top=top, n=n, w=w, reset_and_induction=passed))
    for fmt in READ:
        with TemporaryDirectory() as temp:
            faults[fmt] = prove(Path(temp), compiler, root, "frame", 5, 8, fmt, mutant=True)
    print(json.dumps(dict(compiler=run(HERE, compiler, "--version").strip(),
                          yosys=run(HERE, "yosys", "-V").strip(),
                          cases=proofs, last_tied_to_valid=faults), indent=2))


if __name__ == "__main__":
    main()
