"""Run the six native feature configurations without loading historical trial kits."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import os
from pathlib import Path
import subprocess
import sys
import tomllib

from ..stage77matrix.__main__ import aliases, load, profile, rust
from ..stage77matrix.products import compare
from . import CONFIGS, HERE, VERSION, digest, encode, require, review

OPTIONS = {
    "default": (), "jit": ("--features", "llvm-orc"),
    "legacy": ("--no-default-features",),
    "combined": ("--features", "llvm-orc,experimental-ram-forwarding,experimental-rtlil-forwarding"),
    "forward": ("--features", "experimental-ram-forwarding"),
    "word": ("--features", "experimental-rtlil-forwarding"),
}
ALIASES = {"local-types": "local_types", "word-ops": "word_ops", "product": "full_product",
           "data": "named_data", "generate": "static_generate", "functions": "pure_functions",
           "interfaces": "native_interfaces", "native": "native_system", "reset-budgets": "reset_budget"}
EXTRA_TESTS = ("hierarchy_perf", "expansion_limits", "sim_expansion", "timing_preflight",
               "timing_scale", "storage_mcu", "storage_vectors")


def output(*argv):
    return subprocess.check_output(argv, text=True).strip()


def clean():
    require(Path.cwd() == HERE.parents[1] and not output("git", "status", "--porcelain"), "dirty source")
    return output("git", "rev-parse", "HEAD")


def command(log, argv, **env):
    with log.open("xb") as sink:
        subprocess.run(argv, env={**os.environ, **env}, stdout=sink, stderr=subprocess.STDOUT, check=True)


def run(work, cache, jobs):
    revision = clean()
    require(set(OPTIONS) == set(CONFIGS), "missing profile")
    cargo = tomllib.loads(Path("Cargo.toml").read_text())
    require(cargo["package"]["version"] == VERSION, "wrong version")
    work.mkdir(parents=True)
    for var in ("XDL_COMPILER", "XDL", "XDL_EDITOR_COMPILER", "CARGO_TARGET_DIR"):
        os.environ.pop(var, None)
    os.environ.update(CARGO_NET_OFFLINE="true", XDL_STORAGE_MCU=str(work/"mcu.json"),
                      XDL_STORAGE_DIR=str(work/"inputs"))
    command(work / "mcu.log", [sys.executable, "-m", "experiments.stage8b.mcu",
                               "--export", os.environ["XDL_STORAGE_MCU"]])
    command(work / "storage.log", [sys.executable, "-m", "experiments.stage8b.storage",
                                   "--export", os.environ["XDL_STORAGE_DIR"]])
    command(work / "fmt.log", ["cargo", "fmt", "--all", "--", "--check"])

    def binary(name):
        exe = cache/name/"release/xdl"
        require(output(exe, "--version") == "xdl " + VERSION, f"{name} version")
        return digest(exe.read_bytes())

    def cargo_run(name, tag, action, *args):
        command(work / f"{name}-{tag}.log",
                ["cargo", action, "--locked", "-j", str(jobs), *OPTIONS[name], *args],
                CARGO_TARGET_DIR=str(cache/name))

    def build(name):
        cargo_run(name, "build", "build", "--release", "--bin", "xdl")
        return name, binary(name)

    def test(name):
        cargo_run(name, "tests", "test", "--release", "--all-targets", "--no-fail-fast")
        cargo_run(name, "clippy", "clippy", "--all-targets", "--", "-D", "warnings")
        targets = [s for item in EXTRA_TESTS for s in ("--test", item)]
        cargo_run(name, "more", "test", "--release", *targets, "--", "--ignored", "--test-threads=1")
        return name, profile(work, name)

    def compatible():
        for alias, suite in ALIASES.items():
            command(work / f"alias-{alias}.log", [
                "cargo", "test", "--locked", "-j", str(jobs), "--test", suite,
                "--no-default-features", "--features", f"experimental-{alias}"],
                CARGO_TARGET_DIR=str(cache/"aliases"))

    with ThreadPoolExecutor(max_workers=len(CONFIGS)+1) as pool:
        hashes = dict(pool.map(build, OPTIONS))
        programs = dict(revision=revision, version=VERSION, hashes=hashes, rustc=output("rustc", "-V"))
        (work / "programs.json").write_bytes(encode(programs))
        print("built", programs, flush=True)
        old_names = pool.submit(compatible)
        profiles = dict(pool.map(test, OPTIONS))
        old_names.result()
    totals = aliases(work, cargo["features"])
    exe = cache/"default/release/xdl"
    for name, suffix in (("stage5", ["--json", work/"5.json"]), ("stage5.check_extra", [])):
        command(work / f"{name}.log", [sys.executable, "-m", f"experiments.{name}",
                                       "--compiler", exe, *suffix])
    five = load(work/"5.json")
    require(five["mode"] == "candidate" and five["partial"] is False and five["revision"] == revision
            and five["executable"] == str(exe) and five["sha256"] == hashes["default"]
            and five["compiler_version"] == "xdl " + VERSION and five["status"] == "ok", "stage5 identity")
    extra = (work/"stage5.check_extra.log").read_text().splitlines()
    require(extra[0] == f"{exe} {hashes['default']}", "different extra compiler")
    for row in five["results"]:
        row.pop("compile_ms", None)
    tools = {k: five[k] for k in ("iverilog", "vvp", "yosys")}
    details = dict(programs=programs, tools=tools, stage5=five["results"], extra=extra[1:],
                   aliases={k: sorted(rust(work/f"alias-{k}.log")[0]) for k in totals},
                   profiles={}, ignored={}, rerun={})
    for name in CONFIGS:
        passed, ignored = rust(work/f"{name}-tests.log")
        details["profiles"][name] = sorted(passed)
        details["ignored"][name] = sorted(ignored)
        details["rerun"][name] = sorted(rust(work/f"{name}-more.log")[0])
    product = compare(exe, cache/"legacy/release/xdl")
    require(clean() == revision and hashes == {n: binary(n) for n in CONFIGS}, "changed sources or programs")
    report = dict(**programs, lock=digest(Path("Cargo.lock").read_bytes()), aliases=totals,
                  profiles=profiles, tools=tools, product=product, acceptance=len(five["results"]),
                  details=digest(encode(details)))
    (work/"details.json.gz").write_bytes(gzip.compress(encode(details), mtime=0))
    review(report, revision, work)
    (work/"results.json").write_bytes(encode(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, help="new results directory for a clean 1.0.1 checkout")
    parser.add_argument("--cache", type=Path, help="parent directory for separate Cargo targets")
    parser.add_argument("--jobs", type=int, default=4, help="Cargo jobs per profile")
    parser.add_argument("--revision", help="expected revision for offline review")
    args = parser.parse_args()
    if bool(args.run) != bool(args.cache):
        parser.error("provide --run and --cache together")
    folder = args.run.resolve() if args.run else HERE
    if args.run:
        run(folder, args.cache.resolve(), args.jobs)
    data = load(folder/"results.json")
    result = review(data, args.revision or data["revision"], folder)
    print(encode(result).decode(), end="")
