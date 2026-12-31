"""Rebuild the pinned nv_small Verilator experiment in target/n5 only."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from time import perf_counter_ns

from ..example_history import ROOT as FIXTURE
from . import ARCHIVE, CASE, REV, SOURCES
from .overlay import create, extend, fetch, PARTS


ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT/"target/n5"
HW = BASE/("hw-"+REV)
OUT = HW/"outdir/nv_small"
TEST = HW/"verif/tests/trace_tests/nv_small"/CASE
TRACE = BASE/"trace"
BLOB = TRACE/"trace.bin"
RTL = BASE/"xumi"
XUMI = ROOT/"target/release/xumi"
RUNS = ("plain", "fpga_plain", "obs", "joined", "fpga", "fpga_joined", "extended", "fetched")
BLOCKS = dict(bank="N5Select", mask="N5Mask", dot="N5Dot", sum="N5Sum")


def digest(path):
    h = sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()


def verify():
    for key, expected in SOURCES.items():
        path = (TEST if key.startswith(CASE) else HW)/key
        if digest(path) != expected:
            raise ValueError(f"wrong pinned input {path}")
    if digest(BLOB) != "4ed828145505542cb46d8efbd1475e9b36f5ac25076e72230101999698a56781":
        raise ValueError("unexpected trace.bin")


def invoke(args, log, cwd, *, timeout=600, codes=(0,), env=None):
    start = perf_counter_ns()
    with (BASE/log).open("wb") as output:
        proc = subprocess.run(args, cwd=cwd, timeout=timeout, stdout=output,
                              stderr=subprocess.STDOUT, env=env)
    if proc.returncode not in codes:
        raise RuntimeError(f"{args[0]} exited {proc.returncode}, see {BASE/log}")
    return perf_counter_ns()-start


def environment():
    (BASE/"tmp").mkdir(parents=True, exist_ok=True)
    os.environ.update(TMPDIR=str(BASE/"tmp"), PYTHONPYCACHEPREFIX=str(BASE/"pycache"),
                      XDG_CACHE_HOME=str(BASE/"cache"))
    local = BASE/"tools/usr"
    if local.exists():
        os.environ["PATH"] = f"{local}/bin:"+os.environ["PATH"]
        os.environ["PERL5LIB"] = f"{local}/share/perl5:"+os.getenv("PERL5LIB", "")
        if (local/"share/verilator").is_dir():
            os.environ["VERILATOR_ROOT"] = str(local/"share/verilator")


def prepare():
    archive = BASE/"hw.tgz"
    if digest(archive) != ARCHIVE:
        raise ValueError("source archive mismatch")
    if HW.exists():
        raise FileExistsError(f"use an empty source directory for extraction: {HW}")
    invoke(["tar", "-xzf", archive], "extract.log", BASE)
    tools = {"CPP": "cpp", "GCC": "gcc", "CXX": "g++", "CLANG": "clang",
             "PERL": "perl", "JAVA": "java", "PYTHON": "python3"}
    options = []
    for key, exe in tools.items():
        path = shutil.which(exe)
        if not path:
            raise FileNotFoundError(exe)
        options.append(f"NV_{key}={path}")
    invoke(["make", "USE_NV_ENV=1", "NV_PROJ=nv_small", "NV_USE_DESIGNWARE=1", *options],
           "tree.log", HW)
    invoke(["tools/bin/tmake", "-build", "vmod"], "tmake.log", HW)
    if "nv_small: PASS" not in (BASE/"tmake.log").read_text():
        raise ValueError("missing tmake completion")
    TRACE.mkdir(exist_ok=True)
    invoke([sys.executable, HW/"verif/tools/nvdla_trace_parser.py", "--file_path", TEST/f"{CASE}.cfg"],
           "parse.log", TRACE)
    invoke([sys.executable, HW/"verif/verilator/new_trace_to_verilator.py", ".", "trace.bin"],
           "convert.log", TRACE, env=dict(os.environ, PYTHONPATH=str(OUT/"spec/manual")))
    verify()


def unit(name):
    args = [XUMI, f"examples/n5/{name}.xdl"]
    if name == "N5Dot":
        args += ["--lib", "examples/n5/N5Product.xdl", "--lib", "examples/mac/Mul8.xdl"]
    return args


def emit(names):
    RTL.mkdir(exist_ok=True)
    for name in names:
        with (RTL/f"{name}.sv").open("wb") as f:
            subprocess.run([*unit(name), "--emit", "sv"], cwd=FIXTURE, stdout=f, check=True)


def run(label, jobs):
    verify()
    folder = OUT/label
    folder.mkdir(exist_ok=True)
    driver = HW/"verif/verilator"
    extra = []
    if label.endswith("plain"):
        shutil.copyfile(driver/"nvdla.cpp", folder/"nvdla.cpp")
    else:
        use_xumi = label.endswith("joined") or label in ("extended", "fetched")
        create(OUT, folder, PARTS if use_xumi else ())
        if use_xumi:
            names = list(BLOCKS.values())
            if label in ("extended", "fetched"):
                extend(OUT, folder)
                names += ["N5Bank", "N5Partial", "N5Cursor"]
                extra.extend(sorted(folder.glob("nv_ram_rws_*.v")))
            if label == "fetched":
                fetch(OUT, folder)
                names += ["N5ReadData", "N5ReadWeight", "N5Feature"]
            emit(names)
            extra.extend(sorted(RTL/f"{name}.sv" for name in names))
        extra.extend(sorted(folder.glob("NV_NVDLA_*.v")))
    if label.startswith("fpga"):
        extra.append(OUT/"vmod/rams/fpga/model/nv_ram_rws_16x272.v")
    libs = []
    for source in sorted((OUT/"vmod/fifos").glob("*.v")):
        libs += ["-v", source]
    gen = invoke(["verilator", "--cc", "-I"+str(OUT/"vmod/rams/model"), *libs, "--exe",
                  *extra, "-f", "verilator_nv_small.f", "--Mdir", folder, "--no-timing",
                  "--compiler", "clang", "--output-split", "15000", "nvdla.cpp"],
                 f"{label}-gen.log", driver)
    cc = invoke(["make", "-f", "VNV_nvdla.mk", f"-j{jobs}", "CXX=clang++", "LINK=clang++",
                 "OPT_FAST=-O0" if label.endswith("plain") else "OPT_FAST=-O1", "OPT_SLOW=-O0"],
                f"{label}-cc.log", folder)
    sim = invoke([folder/"VNV_nvdla", "trace.bin"], f"{label}.log", TRACE,
                 timeout=300, codes=(0, 1))
    log = (BASE/f"{label}.log").read_text()
    if "done at " not in log or not ("*** CRC matched" in log or "*** FAIL: CRC mismatch" in log):
        raise ValueError(f"incomplete workload: {label}")
    result = dict(generation_ns=gen, compile_ns=cc, simulation_ns=sim,
                  executable_bytes=(folder/"VNV_nvdla").stat().st_size,
                  log=digest(BASE/f"{label}.log"), matched="*** PASS" in log)
    (BASE/f"{label}-time.json").write_text(json.dumps(result)+"\n")
    print(label, result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", action="store_true", help="extract pinned archive and run tmake")
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("runs", nargs="*", metavar="RUN", help=", ".join(RUNS))
    args = parser.parse_args()
    if args.jobs < 1 or set(args.runs)-set(RUNS):
        parser.error("positive job count and named runs required")
    environment()
    if args.prepare:
        prepare()
    for label in args.runs:
        run(label, args.jobs)


if __name__ == "__main__":
    main()
