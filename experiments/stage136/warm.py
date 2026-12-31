"""Interleave tag-width requests on parameterized copies of the frozen submissions."""
import argparse
from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
import subprocess
from time import perf_counter_ns

from ..stage94.check import run, simulate
from .bench import ROOT, bench
from .oracle import trace

TOOLS = Path(os.environ.get("TOOLS94", "target/stage94")).resolve()
JAVA = ["java", "-XX:ActiveProcessorCount=2"]
LANES = ("xumi", "chisel", "veryl", "spinal", "xumi-v1")


def prepare(work, lane, compiler):
    lang = lane.split("-")[0]
    work.mkdir()
    trial, = (ROOT / lang / "after").glob("Trial.*")
    code = trial.read_text()
    if lang == "xumi":
        code = code.replace("module Trial(", "module Trial[T: pos = 6](")
        code = code.replace("uint[6]", "uint[T]").replace("15, 8)", "T + 9, T + 2)")
        (work / trial.name).write_text(code.replace("7, 2)", "T + 1, 2)"))
        return [compiler, "--session-v1"] if lane == "xumi-v1" else None
    if lang == "veryl":
        (work / trial.name).write_text(code.replace("logic<6>", "logic<$prop::TAG>"))
        return None
    source = code.split("object ")[0].replace("class Trial ", "class Trial(w: Int) ")
    if lang == "chisel":
        source = source.replace("class Sample ", "class Sample(w: Int) ")
        source = source.replace("6.W", "w.W").replace("new Sample", "new Sample(w)")
        emit = 'Files.writeString(Path.of("Trial.fir"), ChiselStage.emitCHIRRTL(new Trial(w)))'
        lib = TOOLS / lang / "lib"
    else:
        source = source.replace("class Capture()", "class Capture(w: Int)")
        source = source.replace("6 bits", "w bits").replace("Capture()", "Capture(w)")
        emit = 'SpinalConfig(headerWithRepoHash=false).generateSystemVerilog(new Trial(w))'
        lib = TOOLS / lang / "jars"
    (work / trial.name).write_text(source + f"""
object Bench {{
  def main(args: Array[String]): Unit = scala.io.Source.stdin.getLines().foreach {{ input =>
    val w = input.toInt
    {emit}
    println("READY")
  }}
}}
""")
    plugin, = lib.glob("*-plugin*.jar")
    run(work, *JAVA, "-cp", f"{lib}/*", "scala.tools.nsc.Main", "-usejavacp",
        f"-Xplugin:{plugin}", trial.name)
    return [*JAVA, "-cp", f".:{lib}/*", "Bench"]


def sample(work, lane, server, compiler, width, rows):
    bench(work, True, rows, tag_bits=width)
    sv = work / "Trial.sv"
    sv.unlink(missing_ok=True)
    if lane == "veryl":
        (work / "Veryl.toml").write_text(f"""[project]
name = "capture"
version = "0.1.0"
[build]
omit_project_prefix = true
exclude_std = true
[properties]
TAG={width}
""")
    start = perf_counter_ns()
    if lane == "veryl":
        run(work, TOOLS / "veryl/bin/veryl", "build")
    elif lane == "xumi":
        run(work, compiler, "Trial.xum", "-P", f"T={width}", "--emit", "sv", "-o", sv)
    elif lane == "xumi-v1":
        message = dict(version=1, top="Trial.xum", params=dict(T=width), emit=["sv"])
        print(json.dumps(message), file=server.stdin, flush=True)
        reply = json.loads(server.stdout.readline())
        if not reply["ok"]:
            raise ValueError(reply)
        sv.write_text(reply["artifacts"]["sv"])
    else:
        print(width, file=server.stdin, flush=True)
        for line in server.stdout:
            if line.strip() == "READY":
                break
        else:
            raise ValueError(f"{lane} did not finish generation")
        if lane == "chisel":
            run(work, TOOLS / "chisel/bin/firtool", "Trial.fir", "--num-threads=2",
                "--disable-all-randomization", "--default-layer-specialization=disable",
                "--lowering-options=disallowPackedArrays,disallowLocalVariables", "-o", sv)
    emitted = perf_counter_ns()
    simulate(work, "Trial.sv", "Trial", len(rows))
    end = perf_counter_ns()
    return (emitted-start)//1000, (end-start)//1000


def measure(out, compiler):
    os.environ["RAYON_NUM_THREADS"] = "2"
    out.mkdir(parents=True)
    rows = trace(True, False)[0] + trace(True, True)[0]
    narrow = [[{k: v & 31 if k in ("tag", "a_tag", "b_tag") else v for k, v in group.items()}
               for group in row] for row in rows]
    commands = {lane: prepare(out / lane, lane, compiler) for lane in LANES}
    servers = {}
    with ExitStack() as stack:
        log = stack.enter_context((out / "samples.csv").open("w"))
        writer = csv.writer(log, lineterminator="\n")
        writer.writerow(("round", "lane", "bits", "generate_us", "checked_us", "load"))
        for i in range(12):
            for width in ((6,) if not i else (5, 6)):
                offset = i % len(LANES)
                for lane in LANES[offset:] + LANES[:offset]:
                    if not i and commands[lane]:
                        servers[lane] = stack.enter_context(subprocess.Popen(
                            commands[lane], cwd=out / lane, text=True,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE))
                    timing = sample(out / lane, lane, servers.get(lane), compiler, width,
                                    narrow if width == 5 else rows)
                    writer.writerow((i, lane, width, *timing, os.getloadavg()[0]))
                    log.flush()
                if (out / "xumi/Trial.sv").read_bytes() != (out / "xumi-v1/Trial.sv").read_bytes():
                    raise ValueError(f"Xumi CLI/session mismatch: {i}, {width}")
        for proc in servers.values():
            proc.stdin.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    measure(args.out.resolve(), args.compiler.resolve(strict=True))
