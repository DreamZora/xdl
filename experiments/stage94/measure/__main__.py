"""Time MAC edits through checked SV, with a separate long-lived Scala generator."""
import argparse
from contextlib import ExitStack
import csv
import os
from pathlib import Path
import re
import subprocess
from time import monotonic_ns as now

from ..check import bench
from ..spec import MAC

ROOT = Path("target/stage94").resolve()
HERE = Path(__file__).resolve().parent
LANGS = ("xdl", "chisel", "spinal", "veryl")
COLD = ("initial", "leaf", "port", "bad", "restore")
JAVA = ["java", "-XX:ActiveProcessorCount=2"]
TOML = """[project]
name = "mac"
version = "0.1.0"
[build]
omit_project_prefix = true
exclude_std = true
[properties]
W={0}
S={1}
L={2}
"""


def setup(work, lang):
    work.mkdir()
    source = HERE.parent / lang
    if lang in ("chisel", "spinal"):
        launcher = "Emit" if lang == "chisel" else "Generate"
        head = (source / f"{launcher}.scala").read_text().split("object " + launcher)[0]
        main = (HERE / (lang.title() + ".scala")).read_text()
        (work / "Bench.scala").write_text(head + main)
        name = "Mac.scala"
    else:
        name = "mac." + lang
    return work / name, (source / name).read_text()


def compiler(lang, classes):
    lib = ROOT / lang / ("lib" if lang == "chisel" else "jars")
    plugin, = lib.glob("*-plugin*.jar")
    cp = f"{lib}/*"
    return [*JAVA, "-cp", cp, "scala.tools.nsc.Main", "-usejavacp", f"-Xplugin:{plugin}",
            "-d", str(classes), "Bench.scala", "Mac.scala"]


def java(lang, classes):
    lib = ROOT / lang / ("lib" if lang == "chisel" else "jars")
    return [*JAVA, "-cp", f"{classes}:{lib}/*", "Bench"]


def edit(source, lang, change):
    if change == "port":
        return re.sub(r"\bxa\b", "lhs", source)
    operand = {"xdl": "xa, xb)", "veryl": "a * b;", "spinal": "xa.asSInt * xb.asSInt",
               "chisel": "xa.asSInt * xb.asSInt"}[lang]
    if change == "leaf":
        replacement = {"xdl": "xb, xa)", "veryl": "b * a;"}.get(lang, "xb.asSInt * xa.asSInt")
    elif change == "bad":
        replacement = operand.replace("a" if lang == "veryl" else "xa", "missing_input", 1)
    else:
        return source
    if source.count(operand) != 1:
        raise ValueError("edit target changed")
    return source.replace(operand, replacement)


def timed(work, cmd, *, request=None, bad=False):
    command = ["/usr/bin/time", "-o", "rss", "-f", "%M", *cmd]
    if bad:
        finished = None
        lines = []
        with subprocess.Popen(["timeout", "60", *command], cwd=work, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            for line in proc.stdout:
                if finished is None and "missing_input" in line:
                    finished = now()
                lines.append(line)
        output = "".join(lines)
        if proc.returncode not in (1, 2) or finished is None:
            raise ValueError(f"missing expected diagnostic: {output}")
        (work / "diagnostic.log").write_text(output)
    else:
        result = subprocess.run(command, cwd=work, capture_output=True, text=True,
                                timeout=60, input=request)
        finished = now()
        output = result.stdout + result.stderr
        if result.returncode:
            raise RuntimeError(output[-1600:])
    return finished, int((work / "rss").read_text().splitlines()[-1]), output


def generate(work, lang, key, phase, index, source, xdl, server):
    mac, original = source
    w, s, l = MAC[key]
    params = f"{w} {s} {l}\n"
    sv = work / "mac.sv"
    sv.unlink(missing_ok=True)
    scala = lang in ("chisel", "spinal")
    cold = phase in COLD
    bad = phase == "bad"
    if cold:
        mac.write_text(edit(original, lang, phase))
    if lang == "veryl":
        (work / "Veryl.toml").write_text(TOML.format(w, s, l))
    if scala and cold:
        classes = work / f"classes{phase}{index}"
        classes.mkdir()
    start = now()
    peak = 0
    if scala:
        if cold:
            stamp, peak, _ = timed(work, compiler(lang, classes), bad=bad)
            if not bad:
                stamp, memory, _ = timed(work, java(lang, classes), request=params)
                peak = max(memory, peak)
        else:
            jvm = server[lang]
            jvm.stdin.write(params)
            jvm.stdin.flush()
            for line in jvm.stdout:
                if line.strip() == "READY":
                    break
            else:
                raise RuntimeError(f"{lang}: generator stopped")
            stamp = now()
            peak = int(re.search(r"VmHWM:\s+(\d+)", Path(f"/proc/{jvm.pid}/status").read_text())[1])
        if lang == "chisel" and not bad:
            cmd = [ROOT / lang / "bin/firtool", "mac.fir", "--num-threads=2",
                   "--disable-all-randomization", "--default-layer-specialization=disable",
                   "--lowering-options=disallowPackedArrays,disallowLocalVariables", "-o", "mac.sv"]
            stamp, memory, _ = timed(work, cmd)
            peak = max(memory, peak)
    else:
        if lang == "veryl":
            cmd = [ROOT / lang / "bin/veryl", "build"]
        else:
            cmd = [xdl, "mac.xdl", "-P", f"W={w}", "-P", f"S={s}", "-P", f"L={l}",
                   "--library-root", ROOT / "xdl/stdlib", "--emit", "sv", "-o", "mac.sv"]
        stamp, peak, _ = timed(work, cmd, bad=bad)
    record = dict(lang=lang, phase=phase, key=key, round=index, generate_us=(stamp-start)//1000,
                  generation_peak_kib=peak, load=os.getloadavg()[0])
    if bad:
        if sv.exists():
            raise ValueError(f"{lang}: failed edit left an output")
    else:
        cmd = ["iverilog", "-g2012", "-s", "testbench", "-o", "sim", "mac.sv", "tb.sv"]
        compiled, _, _ = timed(work, cmd)
        done, _, output = timed(work, ["vvp", "sim"])
        if f"PASS {key} 256" not in output:
            raise ValueError(f"unverified output: {output}")
        record.update(compile_us=(compiled-stamp)//1000, run_us=(done-compiled)//1000,
                      checked_us=(done-start)//1000, sv_bytes=sv.stat().st_size)
    return record


def measure(out, xdl, pilot):
    os.environ["RAYON_NUM_THREADS"] = "2"
    out.mkdir(parents=True)
    sources = {lang: setup(out / lang, lang) for lang in LANGS}
    fields = "lang phase key round generate_us generation_peak_kib load compile_us run_us checked_us sv_bytes"
    with ExitStack() as ctx:
        log = ctx.enter_context((out / "samples.csv").open("w"))
        rows = csv.DictWriter(log, fields.split(), lineterminator="\n")
        rows.writeheader()
        server = {}
        def sample(lang, key, phase, i):
            work = out / lang
            bench(work, key)
            if phase == "port":
                tb = work / "tb.sv"
                tb.write_text(tb.read_text().replace(".xa(xa)", ".lhs(xa)"))
            entry = generate(work, lang, key, phase, i, sources[lang], xdl, server)
            rows.writerow(entry)
            log.flush()

        for i in range(1 if pilot else 7):
            print("cold", i, flush=True)
            for phase in COLD:
                for lang in LANGS[i%4:] + LANGS[:i%4]:
                    sample(lang, "mac1", phase, i)
        for lang in LANGS:
            if lang in ("spinal", "chisel"):
                work = out / lang
                server[lang] = ctx.enter_context(subprocess.Popen(
                    java(lang, work / "classesrestore0"), cwd=work, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
            sample(lang, "mac1", "first", 0)
        for i in range(2 if pilot else 101):
            if not i % 10:
                print("params", i, flush=True)
            for key in MAC:
                for lang in LANGS[i%4:] + LANGS[:i%4]:
                    sample(lang, key, "params", i)
        for jvm in server.values():
            jvm.stdin.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compiler", type=Path, default=ROOT / "xdl/target/release/xdl")
    parser.add_argument("--pilot", action="store_true")
    args = parser.parse_args()
    measure(args.out.resolve(), args.compiler.resolve(strict=True), args.pilot)
