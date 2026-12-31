"""Compare a retained parameterized module to independent vectors and concrete hardware."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.replay import FORMATS
from experiments.stage133bind.sandbox import isolate
from experiments.stage170.downstream import run
from .cases import SOURCES, REJECT, ROOT, cases, pair
from .receiver import verify, reject


def overrides(params):
    return [arg for name, value in params.items() for arg in ("-P", f"{name}={str(value).lower()}")]


def emit(source, cmd, top):
    out = f"package-{top}"
    args = [*cmd, "export", top + ".xum", "--out", out, "--format", "sv", "--parametric"]
    if top == "Trial":
        shutil.copyfile(Path(__file__).with_name("history_tb.sv"), source / "history_tb.sv")
        args += ["--example", "history_tb.sv"]
    call(source, *args)
    call(source, *args, "--check")
    package = source / out
    manifest = json.loads((package / "manifest.json").read_text())
    require(manifest["mode"] == "parametric" and manifest["parameters_file"] == "params.json"
            and manifest["signature_scope"] == "default"
            and manifest["compile_order"] == ["design.sv"], manifest)
    if top == "Trial":
        require(manifest["example"] == "example.sv", manifest)
        with tempfile.TemporaryDirectory() as tmp:
            consumer = Path(tmp) / "History receiver"
            shutil.copytree(package, consumer)
            run(consumer, "sha256sum", "-c", "SHA256SUMS")
            run(consumer, "iverilog", "-g2012", "-s", "tb", "-o", "example", "design.sv", "example.sv")
            require("PASS: 13-bit and 65-bit histories" in run(consumer, "vvp", "example"),
                    "delivery example did not finish")
    metadata = json.loads((package / "params.json").read_text())
    require(metadata["format"] == "xumi-parameters-v1" and metadata["top"] == top, metadata)
    expected = {"Trial": {"W": 8, "EXTRA": 0, "TAG_MSB": True},
                "Blink": {"CLK_HZ": 50_000_000, "BLINK_HZ": 2},
                "framed": {"W": 7, "LIMIT": 16}}[top]
    if top == "framed":
        require([item["name"] for item in metadata["derived"]] == ["FRAME"] and
                len(metadata["where"]) == len(metadata["verified"]) == 1, metadata)
    require({p["name"]: p["default"] for p in metadata["parameters"]} == expected, metadata)
    rtl = (package / "design.sv").read_text()
    locations = json.loads((package / "map.json").read_text())
    require(locations["format"] == "xumi-parametric-map-v1" and locations["top"] == top,
            locations)
    original = SOURCES[top].read_text().splitlines()
    require(locations["lines"] and len(locations["lines"]) == len(rtl.splitlines()),
            "missing source lines")
    require(metadata["requirements"] and metadata["reexport"], metadata)
    for guard in metadata["requirements"]:
        require(guard["diagnostic"] in rtl, guard)
    for n, site in enumerate(locations["lines"], 1):
        line = site["at"]
        require(site["sv_line"] == n and
                1 <= line["line"] <= len(original) and
                1 <= line["column"] <= line["end_column"] <= len(original[line["line"]-1]) + 1, site)
    return rtl


def native(args, notice):
    proc = subprocess.run(args, text=True, capture_output=True, timeout=60)
    lines = proc.stderr.splitlines()
    require(proc.returncode == 0 and len(lines) == int(notice)
            and all("NOTICE N_UNVERIFIED_PARAMS: framed" in line for line in lines),
            (args[-7:], proc.returncode, lines[:3]))
    return proc.stdout


def produce(directory, exe, engine, baseline):
    directory.mkdir()
    cmd = [*isolate(exe, directory), "/xumi"]
    for src in SOURCES.values():
        shutil.copyfile(src, directory / src.name)
    for top, params, code in REJECT:
        error = call(directory, *cmd, top + ".xum", *overrides(params), "--emit", "sv", fails=True)
        require(code in error, (top, params, error))
    if not baseline:
        shutil.copyfile(ROOT / "examples/storage/ram.xum", directory / "ram.xum")
        call(directory, *cmd, "ram.xum", "--emit", "sv")
        error = call(directory, *cmd, "export", "ram.xum", "--out", "bad", "--format", "sv",
                     "--parametric", fails=True)
        require(re.search(r"ram\.xum:\d+:\d+: E_PARAMETRIC:", error)
                and not (directory / "bad").exists(), error)
    symbolic = {} if baseline else {top: emit(directory, cmd, top) for top in SOURCES}
    sources = {}
    for case in cases():
        args = [*cmd, case.top + ".xum", *overrides(case.params)]
        rows = "".join(json.dumps(row) + "\n" for row in case.rows)
        (directory / "stim.jsonl").write_text(rows)
        trace = native([*args, "--engine", engine, "--sim", "stim.jsonl"], case.notice)
        n = len(case.rows)
        records = list(map(json.loads, trace.splitlines()))
        require(records.pop() == dict(engine=engine, status="ok", samples=n, checked=n),
                (case.name, trace[-200:]))
        for i, (got, row) in enumerate(zip(records, case.rows, strict=True), 1):
            require(got == dict(sample=i, before=row.get("before"), after=row["expect"]),
                    (case.name, engine, i, got, row))
        sources[case.name] = {fmt: native([*args, "--emit", fmt], case.notice) for fmt in FORMATS}
    return sources, symbolic


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    parser.add_argument("--jit", type=Path, required=True, help="same revision, static LLVM ORC build")
    parser.add_argument("--baseline", action="store_true", help="run only the pre-export controls")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        interpreter = produce(work / "native", args.compiler, "interpreter", args.baseline)
        jit = produce(work / "orc", args.jit, "orc", args.baseline)
        require(interpreter == jit, "ordinary and static ORC builds exported different hardware")
        concrete, symbolic = interpreter
        results = {}
        tests = {test.name: test for test in cases()}
        for name, case in tests.items():
            report = dict(parameters=case.params, samples=len(case.rows),
                          observations=len(case.rows)*2-1, notice=case.notice)
            for fmt, rtl in concrete[name].items():
                report[fmt] = verify(work / (name + "-" + fmt), case, rtl, fmt)
            if not args.baseline:
                report["parametric"] = verify(work / name, case, symbolic[case.top], symbolic=True)
            results[name] = report
        if not args.baseline:
            legs = [tests["mix"], tests["wide"]]
            results["pair"] = verify(work / "pair", pair(*legs), symbolic["Trial"],
                                     symbolic=True, legs=legs)
            failures = []
            for i, (top, params, code) in enumerate(REJECT):
                iv, ys = reject(work / f"invalid-{i}", symbolic[top], top, params)
                failures.append(dict(top=top, parameters=params, native=code,
                                     icarus=iv, yosys=ys))
            results["rejected"] = failures
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
