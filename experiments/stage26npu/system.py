"""Local overlays and single-workload builds. Do not touch historical files."""
import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess

from ..n5.build import BASE, BLOB, HW, OUT, digest, verify
from ..n5.overlay import NOTICE, create, one

HERE = Path(__file__).resolve().parent
BUFFER = "NV_NVDLA_CACC_assembly_buffer.v"
LOGIC = "u_accu_abuf_0.r_nv_ram_rws_16x272.ram_Inst_16X272.ITOP"
MODELS = OUT / "vmod/rams"
MODULE = "nv_ram_rws_16x272.v"
RAM = MODELS / "model/RAMDP_16X272_GL_M1_E2.v"


def sampling_variant(root):
    # Control the read latch only. Keep the original delay lines, writes and clock gates.
    text = RAM.read_text()
    anchor = "always @(*)\n begin\n     if (r0_clk_read)"
    if text.count(anchor) != 1:
        raise ValueError("output latch template changed")
    path = root / RAM.name
    path.write_text(NOTICE + text.replace(anchor, anchor.replace("@(*)", "@(posedge r0_clk_read)")))
    return path


def environment(work):
    tools = BASE / "tools/usr"
    env = os.environ.copy()
    env.update(VERILATOR_ROOT=str(tools / "share/verilator"),
               PATH=f"{tools / 'bin'}:{env['PATH']}", TMPDIR=str(work))
    return env


def probe(root, internal):
    path = OUT / "vmod/nvdla/cacc" / BUFFER
    text = path.read_text()
    fields = ("abuf_rd_en abuf_rd_addr abuf_wr_en abuf_wr_addr abuf_wr_data "
              "abuf_rd_en_d1 abuf_rd_data_ecc abuf_rd_data pwrbus_ram_pd").split()
    if internal:
        fields.extend(f"{LOGIC}.{name}" for name in
                      "we_lat wa_lat wd_lat re_lat ra_lat io.array[0] io.array[1] io.array[2]".split())
    body = '\nimport "DPI-C" function longint n5_tick();\n'
    for edge, name in (("posedge", "P"), ("negedge", "N")):
        body += (f'always @({edge} nvdla_core_clk)\n'
                 f'  $display("N26 {name} %0d' + " %x"*len(fields)
                 + '", n5_tick(), ' + ", ".join(fields) + ');\n')
    if text.count("\nendmodule") != 1:
        raise ValueError("assembly buffer template changed")
    (root / BUFFER).write_text(NOTICE + text.replace("\nendmodule", body + "\nendmodule"))


def invoke(root, command, cwd, log, *, timeout=600, codes=(0,)):
    print(root.name, log, flush=True)
    with (root / log).open("wb") as stream:
        # Keep merged stdout/stderr for byte comparison with the archived driver.
        with subprocess.Popen(command, cwd=cwd, stdout=stream, stderr=subprocess.STDOUT,
                              env=environment(root), start_new_session=True) as proc:
            try:
                proc.wait(timeout=timeout)
            except BaseException:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                raise
    if proc.returncode not in codes:
        raise RuntimeError(f"{command[0]} exit {proc.returncode}, see {root / log}")
    return proc.returncode


def compile_system(root, extra, jobs):
    path = root / "nvdla.cpp"
    path.write_text(one(path.read_text(), "../spec/defs/project.h", str(OUT / "spec/defs/project.h")))
    driver = HW / "verif/verilator"
    libs = [arg for path in sorted((OUT / "vmod/fifos").glob("*.v")) for arg in ("-v", path)]
    invoke(root, ["verilator", "--cc", f"-I{MODELS / 'model'}", *libs, "--exe",
                  *extra, *sorted(root.glob("NV_NVDLA_*.v")), "-f", "verilator_nv_small.f",
                  "--Mdir", root, "--no-timing", "--compiler", "clang", "--output-split", "15000",
                  "nvdla.cpp"], driver, "generate.log")
    invoke(root, ["make", "-f", "VNV_nvdla.mk", f"-j{jobs}", "CXX=clang++", "LINK=clang++",
                  "OPT_FAST=-O1", "OPT_SLOW=-O0"], root, "compile.log")


def simulate(root, program, *, failure=False):
    shutil.copyfile(BLOB, root / "trace.bin")
    code = invoke(root, [program, "trace.bin"], root, "full.log", timeout=300, codes=(0, 1))
    with (root / "full.log").open("rb") as lines, (root / "trace.log").open("wb") as taps, \
            (root / "core.log").open("wb") as core:
        for line in lines:
            (taps if line.startswith(b"N26 ") else core).write(line)
    report = dict(returncode=code, core=digest(root / "core.log"), trace=digest(root / "trace.log"),
                  binary=digest(program))
    (root / "identity.json").write_text(json.dumps(report, indent=2) + "\n")
    print(root.name, report, flush=True)
    models = json.loads((HERE.parent / "n5/results.json").read_text())["models"]
    expected = models["obs" if failure else "fpga"]["paired"]
    if code != int(failure) or report["core"] != expected:
        raise ValueError(f"unexpected driver result: {report}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["original", "default", "explicit", "sample", "fpga"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--program", type=Path, default=OUT / "observed/VNV_nvdla")
    parser.add_argument("--jobs", type=int, choices=range(1, 7), default=4)
    args = parser.parse_args()
    verify()
    root = args.out.resolve()
    root.mkdir(parents=True)
    if args.mode == "original":
        simulate(root, args.program.resolve(), failure=True)
        return
    create(OUT, root)
    probe(root, args.mode in ("default", "explicit", "sample"))
    extra = [MODELS / "fpga/model" / MODULE] if args.mode == "fpga" else []
    if args.mode == "explicit":
        extra.append(RAM)
    if args.mode == "sample":
        extra.append(sampling_variant(root))
    compile_system(root, extra, args.jobs)
    simulate(root, root / "VNV_nvdla", failure=args.mode in ("default", "explicit"))


if __name__ == "__main__":
    main()
