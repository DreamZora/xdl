"""Pin the pre-candidate compiler's rejection and original simulation results."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..stage7a.runner import invoke
from .models import FAULTS, HERE, SPEC, design, digest, prepare, simulate, simulate_parts

EXPRESSIONS = dict(shl="shl(a, k)", shr="shr(a, k)", sar="sar(a, k)",
                   repeat="repeat(bit_at(a, 7), 8)")


def rejects(work, compiler):
    diagnostics = {}
    for name, expr in EXPRESSIONS.items():
        text = ("module Probe(in a: uint[8], in k: uint[3], out y: uint[8]) {\n"
                f"    drive y = {expr}\n}}\n")
        (work / "Probe.xdl").write_text(text)
        proc = invoke(work, [compiler, "Probe.xdl"], "--emit", "ir")
        detail = f"E_CALL: unknown function or wrong arity: {name}/2"
        if proc.returncode != 1 or proc.stdout or detail not in proc.stderr:
            raise ValueError(f"expected {detail}, observed exit {proc.returncode} {proc.stderr}")
        diagnostics[name] = dict(source=text, error=proc.stderr.strip())
    return diagnostics


def collect(root, compiler, linker):
    result = dict(compiler=digest(compiler.read_bytes()), rejects=rejects(root, compiler))
    for key in SPEC:
        case, info = design(key, root, linker)
        work = root / key
        command = prepare(work, compiler, key, "explicit")
        reference = simulate(work, command, case)
        if key == "cpu":
            reference["parts"] = simulate_parts(work, compiler)
        reference["sources"] = {p.name: digest(p.read_bytes()) for p in work.glob("*.xdl")}
        bad = root / (key + "-bad")
        mutant = prepare(bad, compiler, key, "explicit", True)
        reference["fault"] = simulate(bad, mutant, case, FAULTS[key])
        result[key] = dict(model=info, reference=reference)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--linker", default="ld.lld-21")
    parser.add_argument("--json", type=Path, help="write a new report instead of comparing")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        result = collect(Path(tmp), args.compiler.resolve(), args.linker)
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    elif json.loads((HERE / "baseline.json").read_text()) != result:
        raise ValueError("baseline differs")
    print("4 rejected expressions and original CPU + DSP model, parts and faults checked")


if __name__ == "__main__":
    main()
