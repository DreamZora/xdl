"""Optional generic synthesis evidence alongside a native structural diff."""
import json
import subprocess

from xumi_tools.resources.synthesis import combinational_depth


# No caller-supplied paths or names are interpolated into the Yosys script.
SCRIPT = ("read_verilog -sv dut.sv; hierarchy -check -auto-top; "
          "synth -flatten -noabc; check -assert; scc -expect 0; "
          "write_json cells.json; write_verilog -noattr mapped.v")


def run(*args, cwd=None):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise ValueError(f"{args[0]} exited {result.returncode}: {result.stderr.strip()}")
    return result


def measure(work, command):
    """Measure and retain the two real hardware texts in the caller's scratch space."""
    (work / "dut.sv").write_text(run(*command, "--emit", "sv", "--no-source-comments").stdout)
    log = run("yosys", "-qp", SCRIPT, cwd=work)
    modules = json.loads((work / "cells.json").read_bytes())["modules"]
    if len(modules) != 1:
        raise ValueError(f"expected one flattened module, got {list(modules)}")
    top, module = next(iter(modules.items()))
    ff = latches = 0
    logic = {}
    for name, cell in module["cells"].items():
        kind = cell["type"]
        if kind == "$scopeinfo":
            continue
        if not kind.startswith("$_") or any(len(bits) != 1 for bits in cell["connections"].values()):
            raise ValueError(f"unexpected mapped cell {name}: {kind}")
        if "DFF" in kind:
            ff += 1
        elif "LATCH" in kind:
            latches += 1
        else:
            logic[name] = cell
    metrics = dict(flop_bits=ff, latch_bits=latches, comb_cells=len(logic),
                   comb_levels=combinational_depth(logic))
    return dict(top=top, metrics=metrics, warnings=log.stderr.splitlines())


def compare(work, compiler, old, new, options):
    # Native CLI validates options, shared assignments and each scoped binding.
    native = run(compiler, "diff", old, new, "--json", *options)
    structure = json.loads(native.stdout)
    if structure["format"] != "xumi-diff-v1":
        raise ValueError("expected xumi-diff-v1")
    groups = {"shared": [], "--old": [], "--new": []}
    scope = "shared"
    args = iter(options)
    for arg in args:
        if arg in ("--old", "--new"):
            scope = arg
        else:
            groups[scope].extend([arg, next(args)])
    sides = {}
    for side, file in (("old", old), ("new", new)):
        command = [compiler, file, *groups["shared"], *groups["--" + side]]
        folder = work / side
        folder.mkdir()
        sides[side] = measure(folder, command)
    delta = {key: value - sides["old"]["metrics"][key]
             for key, value in sides["new"]["metrics"].items()}
    synthesis = dict(yosys=run("yosys", "-V").stdout.strip(), command=SCRIPT, **sides, delta=delta)
    return dict(structure=structure, notices=native.stderr.splitlines(), synthesis=synthesis)
