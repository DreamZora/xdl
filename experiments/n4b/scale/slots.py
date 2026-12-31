"""Run the emitted SV body once per physical system. Exercise the actual wrappers separately."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage7d.measure import digest, version
from . import project, single
from .native import budget, run

HERE = Path(__file__).resolve().parent


def layers(w, compiler, n):
    _, cmd = project(w, n)
    raw, sv = run(w, [compiler, *cmd, "--emit", "sv"])
    (w/"dut.sv").write_bytes(raw)
    tb = HERE/"slots.cpp"
    # No complete fabric elaboration in Verilator. Compile the actual shared definition.
    _, build = run(w, ["verilator", "--cc", "--build", "-j", "1", "--exe",
                       "--top-module", "ConvDmaSoc", "-Wno-SYMRSVDWORD",
                       "dut.sv", tb])
    execution, image = single()
    (w/"ref").write_text("\n".join(map(str, [len(execution), *execution, *image]))+"\n")
    data, measured = run(w, ["obj_dir/VConvDmaSoc", str(n), "ref"])
    samples = len(execution)+n-1+len(image)
    if data.decode() != "".join(f"y{i} slot={i+1} samples={samples}\n" for i in range(n)):
        raise ValueError("missing system replay")
    return dict(systems=n, samples_each=samples, samples=n*samples, phases=n*(2*samples-1),
                sv=sv, build=build, run=measured, tb=digest(tb), expected=digest(w/"ref"))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--json", type=Path, required=True)
    args = cli.parse_args()
    budget()
    compiler = args.compiler.resolve(strict=True)
    report = dict(compiler=digest(compiler), verilator=version("verilator", "--version"), runs={})
    for n in ((2,) if args.quick else (2, 1537)):
        with TemporaryDirectory() as t:
            report["runs"][n] = layers(Path(t), compiler, n)
        print(n, report["runs"][n]["samples"], flush=True)
    args.json.parent.mkdir(exist_ok=True, parents=True)
    args.json.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")


if __name__ == "__main__":
    main()
