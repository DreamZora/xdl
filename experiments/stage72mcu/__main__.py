"""Rebuild the MCU suite on a single explicitly selected xdl binary."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from time import perf_counter_ns

from xumi_tools.coverage import require
from ..stage7d.measure import digest, version
from . import INPUTS, PINS, ROOT, check, irq_sv, read
from .cost import measure

ORDER = ("r7hw", "irq", "cache", "traps", "shared", "priority", "r5", "dma", "short")


def tools(quick):
    commands = {} if quick else {
        "clang": "--version", "ld.lld-21": "--version", "llvm-objcopy": "--version",
        "llvm-nm": "--version", "llvm-readelf": "--version", "iverilog": "-V",
        "vvp": "-V", "yosys": "-V"}
    commands["/usr/bin/time"] = "--version"
    result = {}
    for name, option in commands.items():
        path = shutil.which(name)
        require(path is not None, f"missing {name}")
        result[name] = dict(version=version(path, option), sha256=digest(Path(path)))
    result["python"] = dict(version=platform.python_version(), sha256=digest(Path(sys.executable)))
    return result


def run(key, out, binary, jobs, fixed):
    module, oracle = INPUTS[key]
    compiler, sha, label = binary
    require(digest(compiler) == sha, "wrong compiler")
    args = ["-m", "experiments."+module, "--compiler", str(compiler), "--json", str(out/(key+".json"))]
    if key == "short":
        args.append("--quick")
    elif key == "r7hw":
        args.extend(["--jobs", str(jobs)])
    log, peak = out/(key+".log"), out/(key+".rss")
    start = perf_counter_ns()
    with log.open("wb") as stream:
        proc = subprocess.run(["/usr/bin/time", "-f", "%M", "-o", peak, sys.executable, *args],
                              cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT, timeout=1200)
    elapsed = perf_counter_ns()-start
    require(proc.returncode == 0, f"{key} exited {proc.returncode}, see {log}")
    file = out/(key+".json")
    actual = read(file)
    verified = check(key, actual, sha, label, fixed)
    require(digest(compiler) == sha and int(peak.read_text()) > 0, f"invalid {key} run")
    print(f"{key} matched {oracle} in {elapsed/1e9:.3f} s", flush=True)
    return dict(status="passed", ns=elapsed, peak_kib=int(peak.read_text()), log_sha256=digest(log),
                report_sha256=digest(file), checked_sha256=verified, reference=oracle, args=args)


def static_elf(path):
    info = subprocess.check_output(["readelf", "-l", "-d", path], env=dict(os.environ, LC_ALL="C"))
    return info.startswith(b"\nElf file type") and b"INTERP" not in info and b"(NEEDED)" not in info


def write(path, record):
    path.write_text(json.dumps(record, sort_keys=True, indent=2)+"\n")


def execute(args, out, binary):
    compiler = binary[0]
    selected = ("short",) if args.quick else ORDER
    env = tools(args.quick)
    record = dict(compiler_sha256=binary[1], version=binary[2], static_verified=args.static, tools=env,
                  quick=args.quick, jobs=args.jobs, runner_revision=version("git", "-C", ROOT, "rev-parse", "HEAD"),
                  runner={p.name: digest(p) for p in Path(__file__).parent.glob("*.py")},
                  reference_sha256={"cache": PINS["cache"]} if args.quick else PINS)
    write(out/"start.json", record)
    fixed = None if args.quick else irq_sv(out, compiler)
    print(f"running {binary[2]} {binary[1]}", flush=True)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        jobs = {name: pool.submit(run, name, out, binary, args.jobs, fixed) for name in selected}
        runs = {name: job.result() for name, job in jobs.items()}
    # Keep the edit, process RSS and replay measurements separate from synthesis.
    cost = None if args.quick else measure(out, compiler)
    require(digest(compiler) == binary[1] and tools(args.quick) == env, "changed input tools")
    if not args.quick:
        full = read(out/"cache.json")["records"]
        for name, short in read(out/"short.json")["records"].items():
            require(full[name] == short, f"short case changed: {name}")
        for name, row in read(out/"r7hw.json")["targets"].items():
            require(row["raw"]["children"] == cost["counts"]["children"]
                    and row["raw"]["definitions"] == cost["counts"]["definitions"], f"{name}: wrong hierarchy")
    write(out/"results.json", record | dict(runs=runs, cost=cost, sv=fixed))
    print(f"{len(runs)} MCU suites passed. Evidence in {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--sha256", help="require a specific xdl digest")
    parser.add_argument("--static", action="store_true", help="require an ELF without INTERP or NEEDED")
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    parser.add_argument("--quick", action="store_true", help="cache retry and two stale-data faults only")
    parser.add_argument("--jobs", type=int, default=4, help="simultaneous suites and R7 export jobs")
    args = parser.parse_args()
    require(args.jobs > 0, "jobs must be positive")
    compiler = args.compiler.resolve(strict=True)
    sha = digest(compiler)
    require(args.sha256 is None or args.sha256 == sha, "wrong candidate digest")
    if args.static:
        require(static_elf(compiler), "expected a static ELF")
    binary = compiler, sha, version(compiler, "--version")
    out = args.out.resolve()
    out.mkdir(parents=True)
    try:
        execute(args, out, binary)
    except Exception as exc:
        write(out/"failure.json", dict(compiler_sha256=sha, error=repr(exc)))
        raise


if __name__ == "__main__":
    main()
