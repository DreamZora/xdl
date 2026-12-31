"""Independent two-state N4 replay. Never run vvp or rewrite an earlier attempt."""
import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess

from xumi_tools.process import ToolFailure, digest, execute, save
from .counter import INDEX
from .freeze import ARCHIVES, PROFILE, require
from .pins import challenge, layout, response


def source(folder, attempt):
    prior = None
    if attempt:
        request = json.loads((folder / "request.json").read_bytes())
        result = json.loads((folder / "result.json").read_bytes())
        if Path(request["argv"][0]).name != "vvp" or request["argv"][1:] != ["sim"]:
            raise ValueError("expected a saved N4 vvp invocation")
        hashes = request["inputs"]
        candidates = set(hashes) - {"tb.v", "sim", "trace.hex"}
        if (len(candidates) != 1 or len(hashes) != 4
                or not re.fullmatch(r"[A-Za-z_]\w*\.(?:sv|v)", next(iter(candidates)))):
            raise ValueError("the saved invocation needs its original RTL, tb.v, sim and trace.hex")
        rtl, = candidates
        base = folder / "inputs"
        prior = dict(status=result["status"], returncode=result["returncode"],
                     signal=result.get("signal"), result_sha256=digest(folder / "result.json"),
                     request_sha256=digest(folder / "request.json"))
    else:
        base, rtl = folder, "compact.v"
        case = json.loads(ARCHIVES[0].read_bytes())["profiles"][PROFILE]
        hashes = {rtl: case["results"]["sv"]["roundtrip"]["mapped"]["sha256"],
                  "tb.v": case["trace"]["bench_sha256"], "trace.hex": case["trace"]["trace_sha256"]}
    for key, value in hashes.items():
        require(digest(base / key), value, key)
    model = layout((base / "tb.v").read_text())
    if attempt:
        require(request["expected_stdout"], f"PASS {model.count}", "completion contract")
    else:
        require(model.outputs, case["trace"]["signals"], "archived pins")
        require(model.count, case["trace"]["samples"], "archived cycles")
    return base, rtl, prior, model, {key: hashes[key] for key in (rtl, "tb.v", "trace.hex")}


def compile_rtl(work, rtl, model, jobs, out):
    sources = [INDEX.name, rtl, "tb.v"]
    (work / INDEX.name).write_bytes(INDEX.read_bytes())
    build = execute(work, "verilator", "--binary", "--timing", "--threads", "1", "-j", str(jobs),
                    "--top-module", "tb", "--x-assign", "0", "--x-initial", "0",
                    "--output-split", "10000", "--output-split-cfuncs", "500", "-Wno-fatal",
                    "-o", "../replay", *sources, inputs=sources, outputs=["replay"],
                    records=out / "build", timeout=900, sample_resources=True)
    if build.status != "ok":
        raise ToolFailure(build)
    warnings = [line for line in build.log("stderr").splitlines() if line.startswith("%Warning")]
    if any(not line.startswith("%Warning-UNOPTFLAT:") for line in warnings):
        raise ValueError(f"unexpected Verilator warning, see {build.directory}")
    if warnings:
        # Packed vector assignments can hide individual bit dependencies.
        # Require an independent SCC check after lowering to single-bit cells.
        read = "read_verilog -sv" if rtl.endswith(".sv") else "read_verilog"
        script = (f"{read} {rtl}; hierarchy -check -top {model.top}; proc; simplemap; "
                  "flatten; check -assert; scc -expect 0")
        check = execute(work, "yosys", "-q", "-p", script, inputs=[rtl],
                        records=out / "scc", timeout=300)
        if check.status != "ok":
            raise ToolFailure(check)
    return build.directory / "work/replay", warnings


def run(folder, attempt, out, jobs):
    if out.is_relative_to(folder) or folder.is_relative_to(out):
        raise ValueError("use a fresh directory outside the original evidence")
    base, rtl, prior, model, hashes = source(folder, attempt)
    out.mkdir(parents=True)
    work = out / "source"
    work.mkdir()
    for key, value in hashes.items():
        shutil.copyfile(base / key, work / key)
        require(digest(work / key), value, "snapshot")
    lines = model.read((work / "trace.hex").read_text())
    data = dict(engine="verilator", simulation="two_state", prior_vvp=prior, inputs=hashes,
                version=subprocess.check_output(["verilator", "--version"], text=True).strip(),
                config_sha256=digest(INDEX), checks={}, outputs=len(model.outputs),
                observed_bits=model.bits, phases=model.count*2-1)
    exe, warnings = compile_rtl(work, rtl, model, jobs, out)
    data.update(warnings=warnings, bit_scc=0 if warnings else None, simulator_sha256=digest(exe))
    if warnings:
        data["yosys"] = subprocess.check_output(["yosys", "-V"], text=True).strip()

    def simulate(path, label):
        trial = execute(path, exe, records=out / label, inputs=["trace.hex"], timeout=900)
        if trial.status != "ok":
            raise ToolFailure(trial)
        if trial.log("stderr"):
            raise ValueError(f"unexpected simulation diagnostics in {trial.directory}")
        return trial.log("stdout")

    baseline = response(model, simulate(work, "original"))
    data["baseline"] = baseline
    if baseline["status"] != "ok":
        data["status"] = "independent_mismatch"
        save(out / "report.json", data)
        return 1, data
    for phase in (["before", "after"] if model.count > 1 else ["after"]):
        mutant, failure, name, bit = challenge(model, lines, phase)
        path = out / phase
        path.mkdir()
        (path / "trace.hex").write_text(mutant)
        text = simulate(path, phase)
        actual = response(model, text)
        require(text.splitlines()[0], failure, phase + " complete failure vector")
        require((actual["port"], actual["bit"]), (name, bit), phase + " first pin")
        data["checks"][phase] = dict(**actual, trace_sha256=digest(path / "trace.hex"))
    require(source(folder, attempt), (base, rtl, prior, model, hashes), "unchanged original")
    retained = prior is not None and prior["status"] != "ok"
    data["status"] = "prior_failure_retained" if retained else "passed"
    save(out / "report.json", data)
    return (2 if retained else 0), data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--attempt", type=Path, help="a trusted N4 vvp process record")
    mode.add_argument("--frozen", type=Path, help="directory containing the three archived N4b inputs")
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--jobs", type=int, choices=range(1, 7), default=2)
    args = cli.parse_args()
    code, report = run((args.frozen or args.attempt).resolve(), args.attempt is not None,
                       args.out.resolve(), args.jobs)
    print(json.dumps(report, indent=2))
    raise SystemExit(code)
