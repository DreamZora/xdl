"""Compare one native xumi with Python binding, both RTL dialects and real netlists."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from . import HERE, fixtures
from .edges import exercise as exercise_edges
from .hardware import parse, physical, replay
from .reference import reference
from ..stage54bind import require, run
from ..stage54bind.trials import digest


def native(command, *args, inputs=None):
    # Only the Rust process gets this environment. Tools run separately.
    result = subprocess.run([*command, *args], env={"PATH": "/nonexistent"},
                            text=True, input=inputs, capture_output=True, timeout=30)
    require(result.returncode == 0, (command, args, result.stderr))
    if "--device" in command and inputs is not None:
        require("Xumi behavior models" in result.stderr and "Physical verification not run" in result.stderr,
                "missing simulation scope diagnostic")
    return result.stdout


def simulated(case, command):
    inputs, expected = case.vectors()
    vectors = "".join(json.dumps(dict(inputs=row, expect=answer["after"])) + "\n"
                      for row, answer in zip(inputs, expected, strict=True))
    rows = [json.loads(line) for line in native(command, "--sim", "-", "--batch-size", "7",
                                               inputs=vectors).splitlines()]
    summary = rows.pop()
    require(summary == dict(checked=len(expected), samples=len(expected), status="ok", engine="interpreter"),
            summary)
    require(rows == expected, f"{case.top.stem}: unexpected logical behavior")
    return summary


def check_binding(native_report, reference_report, rtl):
    require(native_report["simulation"] == "xumi" and native_report["physical_verification"] == "not_run",
            "native report must separate logical simulation from physical checking")
    fmt = rtl.suffix[1:]
    field_line = "rtl_line" if fmt == "v" else "sv_line"
    require(native_report["sha256"][rtl.name] == digest(rtl), "stale output digest")
    for field in ("top", "device", "lock", "sources"):
        require(native_report[field] == reference_report[field], field)
    require(native_report["definitions"].keys() == reference_report["definitions"].keys(),
            "different set of bound modules")
    require(native_report["instances"].keys() == reference_report["instances"].keys(),
            "different set of bound instances")
    lines = rtl.read_text().splitlines()
    for ident, definition in native_report["definitions"].items():
        expected = reference_report["definitions"][ident]
        require(definition["verification"] == dict(status="not_run", cases=0), ident)
        for field in ("logical", "source", "binding", "cell", "parameters", "cell_parameters",
                      "inputs", "outputs", "behavior", "latency", "state_bits", "pins"):
            require(definition[field] == expected[field], (ident, field, definition, expected))
        number = definition[field_line]
        require(1 <= number <= len(lines), (ident, number))
        line = lines[number - 1]
        at = expected["at"]
        comment = f"xumi:{at['line']}:{at['column']} {expected['logical']}"
        require("physical" in line and expected["cell"] in line and comment in line, line)
    for path, site in native_report["instances"].items():
        expected = reference_report["instances"][path]
        for field in ("definition", "binding", "call", "source", "clock", "physical", "connections"):
            require(site[field] == expected[field], (path, field, site, expected))
        require(site[field_line] == native_report["definitions"][site["definition"]][field_line], path)


def trial(case, work, compiler):
    work.mkdir()
    prior, golden = reference(case, work / "python", compiler)
    lock = work / "extensions.lock"
    lock.write_text(json.dumps(prior["lock"], indent=2, sort_keys=True) + "\n")
    command = [compiler, case.top, *case.arguments(), "--extension-lock", lock]
    bound = [*command, "--device", case.device]
    simulation = simulated(case, command)
    require(simulated(case, bound) == simulation, "selected device changed the Xumi model")
    raw = native(bound, "--emit", "binding")
    (work / "binding.json").write_text(raw)
    report = json.loads(raw)
    explicit = [s for d in prior["definitions"].values() for s in ("--select", d["binding"])]
    require(json.loads(native(bound, *explicit, "--emit", "binding")) == report,
            "explicit selections changed the physical plan")
    variants = {}
    for fmt in ("v", "sv"):
        folder = work / fmt
        folder.mkdir()
        plain = folder / ("plain." + fmt)
        plain.write_text(native(command, "--emit", fmt))
        parse(folder, plain, case.top.stem)
        ordinary = replay(case, folder, plain, logical=True)
        rtl = folder / ("bound." + fmt)
        rtl.write_text(native(bound, "--emit", fmt))
        if fmt == "v":
            require(plain.read_bytes() == (work / "python/model.v").read_bytes(), "changed logical RTL")
            require(rtl.read_bytes() == (work / "python/bound.v").read_bytes(), "changed bound Verilog")
        check_binding(report, prior, rtl)
        observed = physical(case, folder, rtl)
        require(observed == golden, (fmt, case.device, observed, golden))
        variants[fmt] = dict(logical=ordinary, physical=observed)
    require(variants["v"] == variants["sv"], "the two RTL dialects disagree")
    return dict(top=case.top.stem, top_sha256=digest(case.top), device=case.device, simulation=simulation,
                bindings={path: site["binding"] for path, site in report["instances"].items()},
                packages={name: pkg["files"] for name, pkg in report["lock"]["packages"].items()},
                models={path.name: digest(path) for path in case.models},
                logical=variants["v"]["logical"], physical=golden,
                compared=["python-v", "native-v", "native-sv"])


def exercise(compiler, models, work):
    tools = dict(compiler=digest(compiler), yosys=run("yosys", "-V").strip(),
                 iverilog=run("iverilog", "-V").splitlines()[0])
    cases = fixtures(work, models / "ice40/cells_sim.v", models / "xilinx/cells_sim.v")
    results = {}
    for name, case in cases.items():
        results[name] = trial(case, work / name, compiler)
        print(name, results[name]["simulation"]["checked"], "logical samples, real RTL and netlists checked",
              flush=True)
    clocks = exercise_edges(work / "clocks", compiler, native)
    require(digest(compiler) == tools["compiler"], "compiler changed during acceptance")
    return dict(tools=tools, cases=results, clocks=clocks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--models", type=Path, help="Yosys data directory containing ice40/ and xilinx/")
    parser.add_argument("--out", type=Path, help="new directory to keep all generated artifacts")
    parser.add_argument("--compare", action="store_true", help="compare except for compiler identity")
    args = parser.parse_args()
    models = args.models or Path(os.environ.get("XUMI_ICE_ROOT", "/usr")) / "share/yosys"
    with tempfile.TemporaryDirectory() as temporary:
        work = (args.out or Path(temporary) / "run").resolve()
        work.mkdir(parents=True)
        result = exercise(args.compiler.resolve(strict=True), models.resolve(strict=True), work)
        (work / "results.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
        if args.compare:
            previous = json.loads((HERE / "results.json").read_bytes())
            if previous["tools"]["compiler"] != result["tools"]["compiler"]:
                print("Compiler changed. Comparing every other field.")
                previous["tools"]["compiler"] = result["tools"]["compiler"]
            require(result == previous, "different 55d EDA report")


if __name__ == "__main__":
    main()
