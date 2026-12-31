"""Qualify the N4b two-job SoC using one explicitly supplied candidate executable."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter_ns

from xumi_tools.coverage import require
from ..n4b import firmware
from ..stage7d.measure import digest, version
from . import HERE, ROOT, check_board, check_extra, load, pins
from .native import hardware, repair, throughput


def save(path, record):
    path.write_text(json.dumps(record, sort_keys=True, indent=2)+"\n")


def invoke(out, name, *args):
    cmd = [sys.executable, "-m", *map(str, args)]
    start = perf_counter_ns()
    save(out/f"{name}.command.json", cmd)
    with (out/f"{name}.log").open("w") as log:
        proc = subprocess.run(["/usr/bin/time", "-f", "%M", "-o", out/f"{name}.rss", *cmd],
                              cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=600)
    elapsed = perf_counter_ns()-start
    require(proc.returncode == 0, f"{name} failed, see {out/name}.log")
    peak_kib = int((out/f"{name}.rss").read_text())
    print(name, "ok", flush=True)
    return dict(ns=elapsed, peak_kib=peak_kib)


def identity(compiler, quick):
    tools = {"xdl": compiler, "python": Path(sys.executable), "time": Path("/usr/bin/time")}
    if not quick:
        for name in ("clang", "ld.lld-21", "llvm-readelf", "llvm-nm", "llvm-objcopy", "iverilog", "vvp"):
            path = shutil.which(name)
            require(path, f"missing tool {name}")
            tools[name] = Path(path)
    return {key: dict(sha256=digest(path), version=version(path, "-V" if key in ("iverilog", "vvp")
                                                          else "--version")) for key, path in tools.items()}


def board(out, compiler, quick):
    name = "poll" if quick else "board"
    cmd = ["experiments.n4b", "--compiler", compiler, "--json", out/f"{name}.json"]
    if quick:
        cmd.extend(["--quick", "--profile", "poll"])
    else:
        cmd.extend(["--export", out/"projects"])
    return invoke(out, name, *cmd)


def history(out):
    invoke(out, "n5", "unittest", "discover", "-s", "experiments/n5", "-t", ".")
    log = (out/"n5.log").read_text()
    require("Ran 14 tests in " in log and log.rstrip().endswith("OK"), "N5 offline checks incomplete")
    archive = load(HERE.parent/"n5/results.json")
    return dict(status="archive_only", rebuilt=False, tests=14, compiler=archive["compiler"],
                crc={key: row["contract"]["crc"] for key, row in archive["models"].items()},
                replacements=archive["integrations"]["fetched"]["modules"])


def candidate(compiler, sha256, static):
    binary = digest(compiler)
    require(sha256 is None or binary == sha256, "wrong candidate digest")
    if static:
        headers = subprocess.check_output(["readelf", "-W", "-l", "-d", compiler],
                                          env=dict(os.environ, LC_ALL="C"))
        require(b"Elf file type" in headers and b"INTERP" not in headers and b"(NEEDED)" not in headers,
                "expected static ELF")
    return binary


def qualify(out, compiler, quick, binary, static):
    tools = identity(compiler, quick)
    require(tools["xdl"]["sha256"] == binary, "changed candidate")
    report = dict(compiler_sha256=binary, version=tools["xdl"]["version"], tools=tools,
                  static_verified=static, inputs=pins(), quick=quick, engine="interpreter",
                  runner_revision=version("git", "-C", ROOT, "rev-parse", "HEAD"),
                  runner={p.name: digest(p) for p in HERE.glob("*.py")})
    save(out/"start.json", report)
    report["cost"] = dict(poll=board(out, compiler, True))
    report["short"] = check_board(load(out/"poll.json"), binary, quick=True)
    if not quick:
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {"board": pool.submit(board, out, compiler, False)}
            for name in ("cache", "recovery"):
                jobs[name] = pool.submit(invoke, out, name, "experiments.n4b."+name,
                                         "--compiler", compiler, "--json", out/f"{name}.json")
            report["n5"] = history(out)
            report["cost"].update({k: job.result() for k, job in jobs.items()})
        report["projects"] = check_board(load(out/"board.json"), binary)
        report.update(check_extra(load(out/"cache.json"), load(out/"recovery.json"), binary))
        report["sv"] = {}
        for profile in firmware.PROFILES:
            folder = out/"projects"/profile
            image = (folder/"fw"/f"{profile}.bin").read_bytes()
            require(image.ljust(firmware.SIZE, b"\0") == firmware.image(profile), "firmware drift")
            report["sv"][profile] = hardware(compiler, folder, profile)
            print(profile, report["sv"][profile]["samples"], "checked SV cycles", flush=True)
        sample = out/"projects/poll_retry"
        report["cost"]["batch"] = throughput(compiler, sample)
        report["cost"]["session"] = repair(compiler, sample)
    require(pins() == report["inputs"] and tools == identity(compiler, quick), "changed tools or reference")
    report["status"] = "short_only" if quick else "passed"
    report["evidence"] = {p.name: digest(p) for p in out.iterdir() if p.is_file()}
    save(out/"results.json", report)
    print(out/"results.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--sha256", help="require this exact candidate digest")
    parser.add_argument("--static", action="store_true", help="require ELF without INTERP or NEEDED")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    binary = candidate(compiler, args.sha256, args.static)
    out = args.out.resolve()
    out.mkdir(parents=True)
    os.environ.update(XDL=str(compiler), XDL_COMPILER=str(compiler), XDL_EDITOR_COMPILER=str(compiler))
    try:
        qualify(out, compiler, args.quick, binary, args.static)
    except Exception as error:
        save(out/"failure.json", dict(compiler=digest(compiler), error=repr(error)))
        raise


if __name__ == "__main__":
    main()
