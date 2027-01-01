"""Export one hierarchy and validate it at an independent, isolated SV consumer."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.stage78lang.replay import call, require
from experiments.stage92.mask.clients import edit
from experiments.stage92.mask.replay import FORMATS
from experiments.stage133bind.sandbox import isolate
from experiments.stage170.downstream import run
from .receiver import cases, metadata, receive, signals

HERE = Path(__file__).resolve().parent
FILES = ["relay.xum", "--lib", "delay_word.xum"]
INVALID = {
    "input_width": {"IN_W": 9},
    "output_width": {"OUT_W": 7},
    "child_limit": {"W": 128},
    "high_bits": {"W": (1 << 64) + 6, "IN_W": 8, "OUT_W": 8},
}


def overrides(params):
    return [arg for k, v in params.items() for arg in ("-P", f"{k}={v}")]


def native(command, case, *args, data=None, exit_code=0):
    result = subprocess.run([*command, *FILES, *overrides(case.params), *args], input=data,
                            text=True, capture_output=True, timeout=60)
    notices = result.stderr.splitlines()
    require(result.returncode == exit_code and len(notices) == int(case.notice)
            and all("NOTICE N_UNVERIFIED_PARAMS: relay" in line for line in notices),
            (case.name, args, result.returncode, result.stderr[:500]))
    return result.stdout


def monitor(command, engine, case, *, disabled=False, bypass=False):
    data = "".join(json.dumps(dict(inputs=dict(row["inputs"], watch=0) if disabled else row["inputs"]))
                   + "\n" for row in case.rows)
    report = json.loads(native(command, case, "--verify", "--engine", engine,
                               "--sim", "-", data=data, exit_code=int(bypass)))
    rule, = report["rules"]
    expected = list(signals(case, disabled=disabled, bypass=bypass))
    count = sum(x != "000" for x in expected)
    status = "untriggered" if disabled else ("failed" if bypass else "bounded_pass")
    require(report["engine"] == engine and report["rows"] == len(case.rows)
            and report["status"] == status and rule["name"] == "pipeline"
            and rule["phase"] == "before" and rule["triggered"] == rule["checked"] == count
            and rule["failures"] == expected.count("111") and rule["unknown"] == 0, report)
    if bypass:
        first = report["first"]
        require(first["row"] == 4 and first["phase"] == "before" and
                first["values"]["q"] == 255 and first["history"]["past(d, 2)"] == 128, first)
    return dict(status=status, checked=count, failures=rule["failures"])


def concrete_design(command, engine, case):
    samples = "".join(json.dumps(row) + "\n" for row in case.rows)
    trace = native(command, case, "--engine", engine, "--sim", "-", data=samples)
    rows = list(map(json.loads, trace.splitlines()))
    n = len(case.rows)
    require(rows.pop() == dict(engine=engine, samples=n, checked=n, status="ok"), case.name)
    for i, (row, ref) in enumerate(zip(rows, case.rows, strict=True), 1):
        require(row == dict(sample=i, before=ref.get("before"), after=ref["expect"]),
                (case.name, engine, i, row, ref))
    return {fmt: native(command, case, "--emit", fmt) for fmt in FORMATS}


def produce(root, binary, engine):
    root.mkdir()
    for file in ("relay.xum", "delay_word.xum", "relay_tb.sv"):
        shutil.copyfile(HERE / file, root / file)
    command = [*isolate(binary, root), "/xumi"]
    top = root / "relay.xum"
    original = top.read_text()
    export = [*command, "export", *FILES, "--format", "sv", "--parametric", "--out"]
    rejects = {}
    for name, args in INVALID.items():
        error = call(root, *command, *FILES, *overrides(args), "--emit", "sv", fails=True)
        code = "E_TYPE" if name.endswith("_width") else "E_CONSTRAINT"
        require(code in error, (name, error))
        rejects[name] = error
    missing = call(root, *export, "kit", "--require", "absent", fails=True)
    require("E_EXPORT_RULE" in missing and "absent" in missing and not (root / "kit").exists(), missing)
    # The mutant has a legal interface, so it must be rejected by behavior, not by the exporter.
    first = next(cases())
    top.write_text(edit(original, "d = first.q", "d = d"))
    checks = {"bypass": monitor(command, engine, first, bypass=True)}
    call(root, *export, "bypass", "--require", "pipeline")
    top.write_text(original.split("    verify", 1)[0] + "}\n")
    call(root, *export, "plain")
    require(not (root / "plain" / "checks.sv").exists(), "removed verification still delivered")
    top.write_text(original)
    emit = [*export, "kit", "--require", "pipeline", "--example", "relay_tb.sv"]
    package = root / "kit"
    result = json.loads(call(root, *emit))
    require(result == json.loads((package / "manifest.json").read_text()), result)
    require(json.loads(call(root, *emit, "--check")) == result, "export changed")
    sources = {file.stem: file.read_text().splitlines() for file in root.glob("*.xum")}
    locations = metadata(package, sources)
    for filename in ("checks.sv", "map.json"):
        path = package / filename
        saved = path.read_bytes()
        path.write_bytes(saved + b"\n")
        require(filename + ": FAILED" in run(package, "sha256sum", "-c", "SHA256SUMS", fail=True), filename)
        error = call(root, *emit, "--check", fails=True)
        require("E_STALE" in error and filename in error, error)
        path.write_bytes(saved)
        call(root, *emit, "--check")
    run(package, "sha256sum", "-c", "SHA256SUMS")
    require(result["example"] == "example.sv" and
            (package / "example.sv").read_bytes() == (HERE / "relay_tb.sv").read_bytes(), result)
    run(package, "iverilog", "-g2012", "-s", "tb", "-o", "example-run",
        "design.sv", "checks.sv", "example.sv")
    example = run(package, "vvp", "example-run")
    require("PASS two instances" in example.splitlines() and
            example.count("NOTICE N_UNVERIFIED_PARAMS") == 1, example)
    checks["disabled"] = monitor(command, engine, first, disabled=True)
    concrete = {}
    for case in cases():
        concrete[case.name] = concrete_design(command, engine, case)
        checks[case.name] = monitor(command, engine, case)
    delivery = dict(rtl=(package / "design.sv").read_text(),
                    checker=(package / "checks.sv").read_text(),
                    fault=(root / "bypass" / "design.sv").read_text(),
                    plain=(root / "plain" / "design.sv").read_text(),
                    concrete=concrete)
    require(delivery["checker"] == (root / "bypass" / "checks.sv").read_text(),
            "an input wiring mutation unexpectedly rewrote the assertion")
    return delivery, dict(compiler=call(root, *command, "--version").strip(),
                          locations=locations, checks=checks, rejected=rejects,
                          missing_rule=missing, restored=["checks.sv", "map.json"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--jit", type=Path, help="static ORC compiler at the same revision")
    parser.add_argument("--out", type=new_report, required=True, help="new directory for report.json")
    args = parser.parse_args()
    report = dict(revision=os.environ.get("GITHUB_SHA"), orc="not_run")
    report["tools"] = {
        name: subprocess.check_output([name, "-V"], text=True, stderr=subprocess.STDOUT,
                                      timeout=20).splitlines()[0]
        for name in ("iverilog", "vvp", "yosys")
    }
    with TemporaryDirectory() as temp:
        work = Path(temp)
        delivery, report["interpreter"] = produce(work / "native", args.compiler, "interpreter")
        if args.jit:
            headers = subprocess.check_output(["readelf", "-Wd", "-l", args.jit], text=True, timeout=20)
            require("INTERP" not in headers and "(NEEDED)" not in headers, "expected a static ORC binary")
            other, report["orc"] = produce(work / "jit", args.jit, "orc")
            require(other == delivery and report["orc"] == report["interpreter"],
                    "the isolated compilers disagree on the hardware or observations")
        # The HDL tests operate on transferred files, never the producer directories.
        report["receiver"] = receive(work, **delivery, invalid=INVALID)
    args.out.mkdir()
    save_report(new_report(args.out / "report.json"), json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
