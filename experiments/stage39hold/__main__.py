"""Run 39c reserved project checks in an empty directory."""
import argparse
import json
from pathlib import Path

from ..stage11.flow import MANIFEST, resolve, tools
from ..stage33b.__main__ import digest
from ..stage33b.audit import require
from .exercise import HERE, FORMATS, EDITS, trace, exercise
from .hardware import synthesis, route
from .paths import paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, default=Path("target/release/xdl"))
    parser.add_argument("--rtl", type=Path, default=Path("target/forward/release/xdl"))
    parser.add_argument("--word", type=Path, default=Path("target/p40/word/release/xdl"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    compilers = dict(default=args.baseline.resolve(), rtl=args.rtl.resolve(), word=args.word.resolve())
    binaries = {k: digest(p) for k, p in compilers.items()}
    require(len(set(binaries.values())) == 3, "duplicate compiler")
    base, model, versions = tools(out, resolve(MANIFEST))
    versions["sha256"]["cells_sim"] = digest(model)
    results = exercise(out, compilers)
    print(results["counts"], flush=True)
    expected = {k: trace(k if k != "good" else None) for k in ("good", *EDITS)}
    hardware = {}
    for version, formats in FORMATS.items():
        for fmt in formats:
            for case, reference in expected.items():
                name = f"{version}/{case}/{fmt}"
                report = synthesis(out, out/version/case, fmt, model, reference)
                if case == "good":
                    report.update(route(out/name, base, model, report["mapped"], reference))
                    report["paths"] = paths(out/name)
                    print(name, report["packed"], report["MHz"], flush=True)
                hardware[name] = report
    require(binaries == {k: digest(p) for k, p in compilers.items()}, "compiler changed during run")
    files = [HERE/"bench.sv", HERE/"oracle.py", *(HERE/"project").iterdir()]
    results.update(compilers=binaries, tools=versions, hardware=hardware,
                   inputs={str(p.relative_to(HERE)): digest(p) for p in files})
    (out/"results.json").write_text(json.dumps(results, indent=2, sort_keys=True)+"\n")
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        changed = [k for k, value in prior.pop("compilers").items() if binaries[k] != value]
        print("different compiler builds", changed)
        results.pop("compilers")
        require(prior == results, "results changed")


if __name__ == "__main__":
    main()
