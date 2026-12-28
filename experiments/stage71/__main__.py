"""Exercise 71b with caller-supplied static and LLVM-enabled executables."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
from shutil import which
import subprocess

from ..stage7d.measure import digest, version
from . import FEEDBACK, FORMATS, HERE, ROOT, arithmetic, edits, errors, replays, require, save


def identity(compiler, orc, receipt):
    programs = dict(static=digest(compiler), orc=digest(orc))
    require(programs["static"] != programs["orc"], "use two different builds")
    require(version(compiler, "--version") == version(orc, "--version"), "different xdl versions")
    for flag, field in [("-d", "NEEDED"), ("-l", "INTERP")]:
        output = subprocess.check_output(["readelf", flag, compiler], text=True)
        require(field not in output, "expected static default xdl")
    data = dict(programs=programs, version=version(compiler, "--version"),
                tools={key: digest(Path(which(key))) for key in ("iverilog", "vvp", "yosys")})
    if receipt:
        report = json.loads(receipt.read_bytes())
        require(all(report["binaries"][k] == v for k, v in programs.items()), "71a binary mismatch")
        require(len(report["commit"]) == 64, "expected full XDL source commit")
        data.update(commit=report["commit"], receipt=digest(receipt))
    return data


def core(compiler, orc, out):
    rows = edits.check(compiler, out)
    require(rows == edits.check(orc, out), "edits changed between static and LLVM builds")
    return dict(edits=rows, arithmetic=arithmetic.check(compiler, orc, out/"arithmetic"))


def validate(suites):
    require(set(suites) == set(FEEDBACK), "missing mandatory suite")
    errors.validate(suites["errors"])
    require(suites["compat"] == replays.reference("stage52compat")["result"], "compat")
    rows = suites["edits"]
    require(len(rows) == 34 and {k for k, r in rows.items() if "code" in r} == set(edits.BAD), "edits")
    for name in edits.BAD:
        edits.reject(name, rows[name])
    for name, entry in rows.items():
        if name.endswith(("-restore", "-repeat")):
            require(entry == rows[name.split("-")[0]], name)
    require(rows["swapped"]["observations"] != rows["pair"]["observations"], "silent swap")
    products = suites["arithmetic"]
    require(products["samples"] == 4096 and set(products["hardware"]) == set(FORMATS) and
            products["engines"]["interpreter"] == products["engines"]["orc"] and
            products["engines"]["orc"]["status"] == "passed", "products")
    public = suites["public"]
    require((public["cases"], public["faults"], public["samples"], len(public["rejected"])) ==
            (56, 24, 9674, 8), "native vs explicit")
    ranges = suites["ranges"]
    require(ranges["designs"] == 9 and ranges["counts"] ==
            dict(safe=13, counterexample=13, intentional_wrap=2, unknown=2), "bounded ranges")
    require(suites["widths"] == dict(configurations=22, samples=1002, first=14), "widths")
    require(suites["names"] == dict(tests=5, fft_samples=1610, fft_faults=5), "bench names")
    require(suites["source_map"]["edits"] == 10 and suites["source_map"]["core"] ==
            [dict(sv=567, v=713)] * 2, "RTL locations")
    mem = suites["memory"]
    require((mem["configurations"], mem["faults"], mem["falling"], mem["samples"]) ==
            (66, 8, 4, 12621), "memory")
    mult = suites["multiclock"]
    ref = replays.reference("stage8c")
    require(mult["cases"] == 12 and mult["totals"] == ref["totals"] and mult["rejected"] == 17
            and mult["first"] == {k: v["expected_first"] for k, v in ref["faults"].items()}
            and set(mult["netmap"]) == {"Relay", "Twins", "frozen_parent", "delayed_sum"}, "multiclock")


def execute(compiler, orc, out, jobs, receipt, compare):
    original = identity(compiler, orc, receipt)
    out.mkdir(parents=True)
    save(out/"identity.json", original)
    suites = {}
    tasks = {
        "core": lambda: core(compiler, orc, out),
        "errors": lambda: dict(errors=errors.run(compiler, orc, out/"errors")),
        "language": lambda: replays.language(compiler, out),
        "public": lambda: replays.public(compiler, orc, out, jobs),
        "memory": lambda: replays.memory(compiler, orc, out, jobs),
        "multiclock": lambda: replays.multiclock(compiler, out, jobs),
    }
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = {pool.submit(run): name for name, run in tasks.items()}
        for handle in as_completed(pending):
            name = pending[handle]
            data = handle.result()
            save(out/(name+".summary.json"), data)
            suites.update(data)
            print(name, "checked", flush=True)
    require(identity(compiler, orc, receipt) == original, "program, receipt or tool changed")
    validate(suites)
    report = dict(identity=original, feedback=FEEDBACK, suites=suites)
    if compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        require(prior["feedback"] == FEEDBACK and prior["identity"]["tools"] == original["tools"],
                "scope or tool drift")
        require(set(prior["suites"]) == set(suites), "reference coverage")
        for key, value in suites.items():
            require(value == prior["suites"][key], f"changed suite: {key}")
    save(out/"results.json", report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--orc", type=Path, required=True)
    parser.add_argument("--receipt", type=Path, help="71a stage51 JSON report for these two programs")
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=3, help="workers per circuit suite")
    parser.add_argument("--compare", action="store_true", help="compare observations to 71b, excluding build identity")
    args = parser.parse_args()
    require(Path.cwd().resolve() == ROOT, "run from the repository root")
    execute(args.compiler.resolve(strict=True), args.orc.resolve(strict=True), args.out.resolve(),
            args.jobs, args.receipt, args.compare)


if __name__ == "__main__":
    main()
