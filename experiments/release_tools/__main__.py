"""Run the release tool and target regressions or verify their receipt offline."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

from ..stage74 import digest
from ..stage74.report import require
from . import CASES, HERE, LSP, ROOT, read, sources, summary, tests, verify


def run(exe, compiler, libs, bundle, work):
    def guard():
        require(digest(exe) == compiler, "wrong executable")

    guard()
    tools = sources()
    work.mkdir(parents=True)
    env = dict(os.environ, XDL=str(exe), XDL_COMPILER=str(exe), XDL_EDITOR_COMPILER=str(exe),
               PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH", None)

    def call(label, module, *args):
        guard()
        print(label, flush=True)
        output = work / f"{label}.stdout"
        with (work / f"{label}.log").open("wb") as log, output.open("wb") as stream:
            subprocess.run([sys.executable, "-m", module, *args], cwd=ROOT, env=env,
                           check=True, stdout=stream, stderr=log, timeout=360)
        guard()
        return output

    def collect(label):
        module = "experiments.stage" + CASES[label]
        target = work / label
        args = ["--compiler", exe]
        if label in ("workspace", "debug"):
            output = call(label, module, *args)
            if label == "workspace":
                workspace = (work / "workspace.log").read_text().strip()
                require("Ran 3 tests in " in workspace and workspace.endswith("\nOK"), "workspace skipped")
            return read(output)
        if label == "mapped":
            args.extend(["--libs", libs])
        if label == "routed":
            args.extend(["--bundle", bundle])
        call(label, module, *args, "--out", target, "--compare")
        return read(target / "results.json")

    with ThreadPoolExecutor(max_workers=2) as pool:
        records = dict(zip(CASES, pool.map(collect, CASES), strict=True))
    records["clocks"] = read(call("clocks", "experiments.stage82t1.global_clocks", "--routes", work / "hx1k"))
    call("lsp", "unittest", "-v", *(f"experiments.stage90editor.test_{name}" for name in LSP))
    cases = tests((work / "lsp.log").read_text())
    evidence = digest(work / "routed/evidence.json.gz")
    require(tools == sources(), "editor sources changed")
    result = summary(compiler, evidence, cases, records)
    verify(result, compiler)
    (work / "results.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expect", required=True, help="independently verified compiler SHA-256")
    parser.add_argument("--check", action="store_true")
    for key in ("compiler", "libs", "bundle", "out"):
        parser.add_argument("--" + key, type=Path)
    args = parser.parse_args()
    if args.check:
        if args.compiler or args.bundle or args.libs:
            parser.error("offline verification only accepts --expect and optional --out")
        revision = None if args.out else read(HERE.parent / "release/build.json")["package"]["commit"]
        report = verify(read((args.out or HERE) / "results.json"), args.expect, revision=revision)
    else:
        if not all((args.compiler, args.out, args.libs, args.bundle)):
            parser.error("supply --compiler --out --libs --bundle")
        report = run(args.compiler.resolve(strict=True), args.expect, args.libs.resolve(strict=True),
                     args.bundle.resolve(strict=True), args.out.resolve())
    print(report["compiler"], len(report["observations"]), "reports and", len(report["lsp"]), "LSP checks")
