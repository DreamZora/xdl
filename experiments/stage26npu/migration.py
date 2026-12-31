"""Migrate the real dot hierarchy to two named libraries and reconnect all ten N5 units."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess

from ..n5.build import BASE, BLOCKS, FIXTURE, OUT, ROOT, Xumi, digest, unit, verify
from ..n5.overlay import PARTS, create, extend, fetch, one
from ..n5.units import FAULTS
from .system import compile_system, probe, simulate

HERE = Path(__file__).resolve().parent
CANDIDATE = ROOT / "target/p20/default/release/xumi"
VECTORS = BASE / "units/dot/vectors.jsonl"
TOP = "N5Dot.xum"
NAMES = ["compute$product$$N5Product", "math$mul$$Mul8"]


def project(work):
    products = work / "products"
    primitives = work / "primitives"
    products.mkdir()
    primitives.mkdir()
    (products / "entry.xum").write_text('library Products { export N5Product from "N5Product.xum" }\n')
    (primitives / "entry.xum").write_text('library Arithmetic { export Mul8 from "Mul8.xum" }\n')
    shutil.copyfile(FIXTURE / "examples/mac/Mul8.xum", primitives / "Mul8.xum")
    product = (FIXTURE / "examples/n5/N5Product.xum").read_text()
    (products / "N5Product.xum").write_text("import math.mul\n" + one(product, "= Mul8(", "= mul.Mul8("))
    top = (FIXTURE / "examples/n5" / TOP).read_text()
    if top.count("= N5Product(") != 8:
        raise ValueError("unexpected dot hierarchy")
    (work / TOP).write_text("import compute.product as P\n" + top.replace("= N5Product(", "= P.N5Product("))
    return [TOP, "--library", "compute.product=products/entry.xum", "--library", "math.mul=primitives/entry.xum"]


def execute(work, args, *, fault=False):
    result = subprocess.run(args, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    if not fault:
        if result.returncode:
            raise ValueError(result.stderr.decode()[:500])
        return result.stdout
    found = re.search(rb":(\d+):\d+: E_MISMATCH: sample (\d+) phase=after signal=(\w+)", result.stderr)
    if not found or result.returncode == 0:
        raise ValueError(f"fault not detected: {result.stderr[:500]}")
    return dict(line=int(found[1]), sample=int(found[2]), pin=found[3].decode())


def check(work, binary, label, args, original):
    simulation = ["--sim", VECTORS, "--batch-size", "256", "--engine", "interpreter"]
    trace = execute(work, [binary, *args, *simulation])
    result = json.loads(trace.splitlines()[-1])
    count = original["samples_per_engine"]
    if result != dict(checked=count, engine="interpreter", samples=count, status="ok"):
        raise ValueError(result)
    fault = work / f"{label}-fault.xum"
    fault.write_text(one((work / args[0]).read_text(), *FAULTS["dot"]))
    failure = execute(work, [binary, fault, *args[1:], *simulation], fault=True)
    expected = original["fault"]
    if failure != dict(sample=expected["sample"], pin=expected["pin"], line=expected["line"] + (label == "imports")):
        raise ValueError(failure)
    return trace, dict(compiler=digest(binary), checked=count, fault=failure)


def migrate(work, binary, baseline):
    ref = json.loads((HERE.parent / "n5/units.json").read_text())["units"]["N5Dot"]
    if digest(VECTORS) != ref["vectors"]:
        raise ValueError("N5Dot vectors changed")
    legacy = [FIXTURE / part if not part.startswith("--") else part for part in unit("N5Dot")[1:]]
    imports = project(work)
    old, a = check(work, baseline, "legacy", legacy, ref)
    new, b = check(work, binary, "imports", imports, ref)
    if old != new:
        raise ValueError("per-vector results differ")
    sv = execute(work, [binary, *imports, "--emit", "sv"]).decode()
    for symbol, instances in zip(NAMES, (8, 1), strict=True):
        if len(re.findall(r"^module\s+" + re.escape(symbol) + r"\s*\(", sv, re.M)) != 1:
            raise ValueError(f"missing declaration {symbol}")
        if len(re.findall(r"^\s*" + re.escape(symbol) + r"\s+", sv, re.M)) != instances:
            raise ValueError(f"unexpected references to {symbol}")
    for name in [*BLOCKS.values(), "N5Bank", "N5Partial", "N5Cursor", "N5ReadData", "N5ReadWeight", "N5Feature"]:
        output = work / (name + ".sv")
        if name == "N5Dot":
            output.write_text(sv)
        else:
            output.write_bytes(execute(FIXTURE, [binary, *unit(name)[1:], "--emit", "sv"]))
    report = dict(vectors=ref["vectors"], legacy=a, imports=b, modules=NAMES, instances_per_definition=[8, 1])
    (work / "migration.json").write_text(json.dumps(report, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, default=CANDIDATE)
    parser.add_argument("--baseline", type=Path, default=Xumi)
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=4)
    parser.add_argument("--units-only", action="store_true")
    args = parser.parse_args()
    verify()
    root = args.out.resolve()
    root.mkdir(parents=True)
    migrate(root, args.compiler.resolve(), args.baseline.resolve())
    if not args.units_only:
        create(OUT, root, PARTS)
        extend(OUT, root)
        fetch(OUT, root)
        probe(root, False)
        extra = sorted(root.glob("nv_ram_rws_*.v")) + sorted(root.glob("N5*.sv"))
        compile_system(root, extra, args.jobs)
        simulate(root, root / "VNV_nvdla")


if __name__ == "__main__":
    main()
