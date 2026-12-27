"""Recheck isolated routed-cell failures against two pinned Yosys model sets."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import which
import subprocess
from tempfile import TemporaryDirectory

from . import HERE, MODELS, verified
from .checks import ADDER, CLOCK, IO, PARAMETERS, check, check_guards, ram_word
from ..stage33b.audit import io_model


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def identity(tool):
    binary = Path(which(tool) or tool).resolve(strict=True)
    version = subprocess.run([binary, "-V"], text=True, timeout=20, check=True,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    return dict(version=version.stdout.splitlines()[0], sha256=digest(binary))


def prepare(root, work, release):
    # Isolate include lookup. No application source or installed model is modified.
    for key, expected in MODELS[release]["sha256"].items():
        if key == "COPYING":
            continue
        path = root/key.removeprefix("techlibs/")
        data = verified(path.read_bytes(), expected, key)
        for view in ("raw", "fixed"):
            folder = work / view
            folder.mkdir(exist_ok=True, parents=True)
            name = "ice.v" if key.startswith("techlibs/ice40/") else path.name
            (folder/name).write_bytes(data)
    old = release == "v0.52"
    name = "cells_sim.v" if old else "cells_sim_ecp5.v"
    bb = "cells_bb.v" if old else "cells_bb_ecp5.v"
    comb = work / "fixed" / (name if old else "common_sim.vh")
    ice = work / "fixed/ice.v"
    text = comb.read_text()
    if text.count("wire FCO =") != 1:
        raise ValueError("unrecognized CCU2 model")
    comb.write_text(text.replace("wire FCO =", "assign FCO ="))
    original = ice.read_text()
    ice.write_text(io_model(original))
    # Each of the two single-block variants runs on the same three pin types.
    start = original.index("module SB_IO (")
    end = original.index("endmodule", start)
    offset = [m.start() + start for m in re.finditer(r"always @\* begin", original[start:end])]
    single = []
    for role, pos in zip(("input", "output"), offset, strict=True):
        path = work / "fixed" / (role+".v")
        path.write_text(original[:pos] + original[pos:].replace("always @* begin", "always_comb begin", 1))
        single.append(path)
    return name, bb, {p.name: digest(p) for p in (comb, ice, *single)}


def invoke(work, bench, *models, top="probe", reject=None, define=()):
    cmd = ["iverilog", "-g2012", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", *define,
           "-s", top, "-o", "probe.vvp", bench, *models]
    result = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=30)
    if reject and result.returncode > 0 and not result.stdout:
        lines = result.stderr.splitlines()
        errors = [re.sub(r"^.*?:\d+: error: ", "", line) for line in lines]
        wanted = ([f"parameter `{p}` not found" for p in PARAMETERS] if reject == "parameters"
                  else [f"Unknown module type: {reject}"])
        actual = sorted(re.sub(r" in `parameter_probe\.\w+`\.$", "", s) for s in errors[:len(wanted)])
        rest = [f"{len(wanted)+1} error(s) during elaboration."]
        if reject != "parameters":
            rest += ["*** These modules were missing:", f"{reject} referenced 1 times.", "***"]
        if actual == wanted and [s.strip() for s in errors[len(wanted):]] == rest:
            return actual
    if reject or result.returncode or result.stdout or result.stderr:
        raise ValueError(f"unexpected elaboration result for {top}: {result.stderr[:500]}")
    sim = subprocess.run(["vvp", "probe.vvp"], cwd=work, timeout=30, text=True,
                         capture_output=True, check=True)
    if sim.stderr:
        raise ValueError(sim.stderr[:500])
    return sim.stdout.splitlines()


def exercise(work, root, release):
    name, bb, edits = prepare(root, work, release)
    raw, fixed = work/"raw", work/"fixed"
    carry, io, packed = HERE.parent/"stage33a/carry.sv", HERE/"io.sv", HERE/"packed.sv"
    original = dict(
        carry=check(ADDER, invoke(raw, carry, name), known=["z"+s[1] for s in ADDER]),
        io=check(IO, invoke(raw, io, "ice.v"), known=["0xxxx", *IO[1:]]),
        clock=invoke(raw, packed, name, top="clock_probe", reject="DCCA"),
        ram=invoke(raw, packed, name, top="ram_probe", reject="TRELLIS_RAMW"),
        parameters=invoke(raw, packed, name, top="parameter_probe", reject="parameters"),
    )
    declarations = dict(
        clock=check(CLOCK, invoke(raw, packed, name, bb, top="clock_probe"), known=list("zzzz")),
        ram=invoke(raw, packed, name, bb, top="ram_probe", reject="TRELLIS_RAMW"),
    )
    negative = carry.read_text().replace(".FCI(pins[2])", ".FCI(1'b0)")
    (fixed/"wrong.sv").write_text(negative)
    fault = invoke(fixed, "wrong.sv", name)
    if fault == ADDER:
        raise ValueError("missing carry input was not detected")
    controls = {role: check(IO, invoke(fixed, io, role+".v"), known=[first, *IO[1:]])
                for role, first in [("input", "00xxx"), ("output", "0x000")]}
    return dict(single_block=controls, commit=MODELS[release]["commit"], raw=original, with_blackboxes=declarations,
                fixed_sha256=edits, fixed=dict(carry=check(ADDER, invoke(fixed, carry, name)),
                                               io=check(IO, invoke(fixed, io, "ice.v"))),
                tied_low=check(ADDER, fault, known=ADDER[:4]*2))


def adapter(work):
    rejected = check_guards(work)

    def observe(top):
        return invoke(work, HERE/"packed.sv", "packed.v", top=top, define=["-DADAPTED"])

    return dict(rejected=rejected, clock=check(CLOCK, observe("clock_probe")),
                ram=check([ram_word(i) for i in range(256)], observe("ram_probe")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path, help="Yosys 0.52 share/yosys or techlibs")
    parser.add_argument("--candidate", required=True, type=Path, help="Yosys 0.72 techlibs")
    parser.add_argument("--compare", action="store_true", help="require an exact match to results.json")
    args = parser.parse_args()
    paths = ["stage33a/carry.sv", "stage33a/physical.py", "stage33b/audit.py",
             "stage37/models.json", "stage37/io.sv", "stage37/packed.sv"]
    with TemporaryDirectory() as base:
        work = Path(base)
        report = dict(tools={k: identity(k) for k in ("iverilog", "vvp")},
                      files={k: digest(HERE.parent/k) for k in paths},
                      models={v: exercise(work/v, root, v) for v, root in
                              [("v0.52", args.baseline), ("v0.72", args.candidate)]},
                      adapter=adapter(work))
    if args.compare and report != json.loads((HERE/"results.json").read_bytes()):
        raise ValueError("the model comparison changed")
    print(json.dumps(report, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
