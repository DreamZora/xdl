"""A pre-registered warehouse receipt trial on two fixed compiler binaries."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..baselines.runner import check_fault
from ..rtl_map.audit import require
from ..stage6a.oracle import vectors_text, _samples, _check
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest, version
from ..stage8a.tracking import FORMATS
from ..stage46h.runner import IMPORT, LIB, MEMBERS
from ..syntax.verify_rtl import ROOT
from . import HERE, MODES, SEAL, case, inject, sealed
from .hardware import trial
from .oracle import FAULTS, WIDTHS


def setup(work, design, mode, name):
    paths = [Path("Ledger.xum")]
    text, fault = inject(design, mode, name)
    (work / paths[0]).write_text(text)
    cmd = [str(paths[0])]
    if mode == "ordinary":
        (work / LIB).mkdir(parents=True)
        for member in ("product", *MEMBERS):
            path = LIB / (member + ".xum")
            (work / path).write_bytes((ROOT / path).read_bytes())
            paths.append(path)
        cmd += ["--library", IMPORT]
    for key, value in design.params.items():
        cmd += ["-P", f"{key}={value}"]
    (work / "vectors.jsonl").write_text(vectors_text(design))
    return cmd, fault, {str(p): digest(work / p) for p in paths}


def replay(work, design, paths, cmd, fault, first):
    results = {}
    for engine, exe in paths.items():
        command = [exe, *cmd, "--sim", "vectors.jsonl", "--engine", engine, "--batch-size", "67"]
        proc = invoke(work, command, timeout=60)
        record = dict(argv=command[1:], code=proc.returncode, error=proc.stderr.strip(),
                      trace=sha256(proc.stdout.encode()).hexdigest())
        if first and (proc.returncode != 0 or proc.stderr):
            results[engine] = record
            continue
        if fault:
            record["site"] = check_fault(proc, command, design, fault)
        else:
            lines = success(proc).splitlines()
            n = len(design.vectors)
            require(len(lines) == n + 1, "trace length")
            _samples(design, lines[:-1])
            _check(lines[-1], dict(engine=engine, samples=n, checked=n, status="ok"), "engine")
        results[engine] = record
    return results


def run_one(design, mode, name, paths, first, quick):
    with TemporaryDirectory(prefix="ledger50-") as tmp:
        work = Path(tmp)
        cmd, fault, files = setup(work, design, mode, name)
        engines = replay(work, design, paths, cmd, fault, first)
        result = dict(files=files, vectors=digest(work / "vectors.jsonl"), samples=len(design.vectors),
                      fault=fault, engines=engines)
        if first or quick:
            return result
        command = [paths["interpreter"], *cmd]
        text = success(invoke(work, command, "--emit", "netmap"))
        (work / "map.json").write_text(text)
        meta = json.loads(text)
        require(meta["sources"] == files, "source hashes")
        verify = ["--verify-map", "map.json"]
        outputs = {}
        for target in FORMATS:
            rtl = success(invoke(work, command, "--emit", target))
            filename = "out." + target
            (work / filename).write_text(rtl)
            verify += ["--verify-" + target, filename]
            outputs[target] = trial(work / target, design, target, rtl, mode == "native", fault)
            require(outputs[target]["sha256"] == meta["outputs"][target]["sha256"], "output hash")
        verified = json.loads(success(invoke(work, command, *verify)))
        require(verified["ok"] and set(verified["verified"]) == {"map", *FORMATS}, "map verification")
        return dict(result, outputs=outputs, netmap=digest(work / "map.json"),
                    instances=len(meta["paths"])-1, definitions=len(meta["definitions"]))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--jit", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--jobs", type=int, choices=range(1, 9), default=4)
    verbosity = cli.add_mutually_exclusive_group()
    verbosity.add_argument("--quick", action="store_true")
    verbosity.add_argument("--first", metavar="REVISION")
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    sealed()
    paths = dict(interpreter=args.compiler.resolve(strict=True), orc=args.jit.resolve(strict=True))
    identities = {n: digest(p) for n, p in paths.items()}
    report = dict(builds=identities, seal=SEAL)
    if args.first:
        report["freeze"] = args.first
    elif not args.quick:
        report["tools"] = dict(yosys=version("yosys", "-V"), iverilog=version("iverilog", "-V"))
    if args.compare and (args.first or args.quick):
        cli.error("--compare requires the full check")
    jobs = [(case(*widths), mode, name) for name in ([None] if args.first else [None, *FAULTS])
            for widths in reversed(WIDTHS) for mode in MODES]

    def check(job):
        design, mode, name = job
        key = f"{design.key}/{mode}/{name or 'clean'}"
        try:
            result = run_one(design, mode, name, paths, args.first, args.quick)
        except Exception as error:
            raise RuntimeError(key) from error
        print(key, result["samples"], flush=True)
        return key, result

    with ThreadPoolExecutor(1 if args.first else args.jobs) as pool:
        report["cases"] = dict(pool.map(check, jobs))
    require(identities == {n: digest(p) for n, p in paths.items()}, "compiler changed")
    with args.out.open("x") as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write("\n")
    if args.compare:
        saved = json.loads((HERE / "results.json").read_bytes())
        require(dict(saved, builds=identities) == json.loads(args.out.read_bytes()), "changed result")
        print("Matching result. Same compilers:", saved["builds"] == identities)
    if args.first:
        require(all(eng["code"] == 0 and not eng["error"] for c in report["cases"].values()
                    for eng in c["engines"].values()), "see saved first diagnostics")


if __name__ == "__main__":
    main()
