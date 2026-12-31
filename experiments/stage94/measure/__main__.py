"""Time MAC edits through checked SV, including resident generator requests."""
import argparse
from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic_ns as now

from ..check import bench
from ..spec import MAC

ROOT = Path("target/stage94").resolve()
HERE = Path(__file__).resolve().parent
LANGS = ("xumi", "chisel", "spinal", "veryl")
WARM = (*LANGS, "xumi-v1")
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
    if lang == "xumi-v1":
        lang = "xumi"
    source = HERE.parent / lang
    if lang in ("chisel", "spinal"):
        launcher = "Emit" if lang == "chisel" else "Generate"
        head = (source / f"{launcher}.scala").read_text().split("object " + launcher)[0]
        main = (HERE / (lang.title() + ".scala")).read_text()
        (work / "Bench.scala").write_text(head + main)
        name = "Mac.scala"
    else:
        name = "mac.xum" if lang == "xumi" else "mac." + lang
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
    operand = {"xumi": "xa, xb)", "veryl": "a * b;", "spinal": "xa.asSInt * xb.asSInt",
               "chisel": "xa.asSInt * xb.asSInt"}[lang]
    if change == "leaf":
        replacement = {"xumi": "xb, xa)", "veryl": "b * a;"}.get(lang, "xb.asSInt * xa.asSInt")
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


def peak_rss(proc):
    status = Path(f"/proc/{proc.pid}/status").read_text()
    return int(re.search(r"VmHWM:\s+(\d+)", status)[1])


def generate(work, lang, key, phase, index, source, xumi, server):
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
    if lang == "xumi-v1":
        params = json.dumps(dict(version=1, top=mac.name, params=dict(W=w, S=s, L=l),
                                 library_roots=[str(ROOT / "xumi/stdlib")], emit=["sv"])) + "\n"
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
            peak = peak_rss(jvm)
        if lang == "chisel" and not bad:
            cmd = [ROOT / lang / "bin/firtool", "mac.fir", "--num-threads=2",
                   "--disable-all-randomization", "--default-layer-specialization=disable",
                   "--lowering-options=disallowPackedArrays,disallowLocalVariables", "-o", "mac.sv"]
            stamp, memory, _ = timed(work, cmd)
            peak = max(memory, peak)
    elif lang == "xumi-v1":
        process = server[lang]
        process.stdin.write(params)
        process.stdin.flush()
        reply = json.loads(process.stdout.readline())
        if not reply["ok"]:
            raise RuntimeError(reply)
        sv.write_text(reply["artifacts"]["sv"])
        stamp = now()
        peak = peak_rss(process)
    else:
        if lang == "veryl":
            cmd = [ROOT / lang / "bin/veryl", "build"]
        else:
            cmd = [xumi, "mac.xum", "-P", f"W={w}", "-P", f"S={s}", "-P", f"L={l}",
                   "--library-root", ROOT / "xumi/stdlib", "--emit", "sv", "-o", "mac.sv"]
        stamp, peak, _ = timed(work, cmd, bad=bad)
    record = dict(lang=lang, phase=phase, key=key, round=index, generate_us=(stamp-start)//1000,
                  generation_peak_kib=peak, load=os.getloadavg()[0])
    if lang == "xumi-v1":
        record.update(rebuilt=" ".join(reply["rebuilt"]), reused=" ".join(reply["reused"]))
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


def measure(out, xumi, pilot, resident=False):
    os.environ["RAYON_NUM_THREADS"] = "2"
    out.mkdir(parents=True)
    langs = WARM if resident else LANGS
    sources = {lang: setup(out / lang, lang) for lang in langs}
    fields = "lang phase key round generate_us generation_peak_kib load compile_us run_us checked_us sv_bytes"
    if resident:
        fields += " rebuilt reused"
        for lang, (mac, original) in sources.items():
            mac.write_text(original)
            if lang in ("spinal", "chisel"):
                classes = mac.parent / "classes"
                classes.mkdir()
                timed(mac.parent, compiler(lang, classes))
    with ExitStack() as ctx:
        log = ctx.enter_context((out / ("warm.csv" if resident else "samples.csv")).open("w"))
        rows = csv.DictWriter(log, fields.split(), lineterminator="\n")
        rows.writeheader()
        server = {}

        def sample(lang, key, phase, i):
            work = out / lang
            bench(work, key)
            if phase == "port":
                tb = work / "tb.sv"
                tb.write_text(tb.read_text().replace(".xa(xa)", ".lhs(xa)"))
            entry = generate(work, lang, key, phase, i, sources[lang], xumi, server)
            rows.writerow(entry)
            log.flush()

        def compare_sv(label):
            if resident and (out / "xumi/mac.sv").read_bytes() != (out / "xumi-v1/mac.sv").read_bytes():
                raise ValueError(f"{label}: session and CLI SV differ")

        if not resident:
            for i in range(1 if pilot else 7):
                print("cold", i, flush=True)
                for phase in COLD:
                    for lang in LANGS[i%4:] + LANGS[:i%4]:
                        sample(lang, "mac1", phase, i)
        for lang in langs:
            work = out / lang
            if lang in ("spinal", "chisel"):
                command = java(lang, work / ("classes" if resident else "classesrestore0"))
            elif lang == "xumi-v1":
                command = [xumi, "--session-v1"]
            else:
                command = None
            if command:
                server[lang] = ctx.enter_context(subprocess.Popen(
                    command, cwd=work, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
            sample(lang, "mac1", "first", 0)
        compare_sv("first")
        for i in range(2 if pilot else 101):
            if not i % 10:
                print("params", i, flush=True)
            offset = i % len(langs)
            for key in MAC:
                for lang in langs[offset:] + langs[:offset]:
                    sample(lang, key, "params", i)
                compare_sv(f"{key} round {i}")
        for process in server.values():
            process.stdin.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--compiler", type=Path, default=ROOT / "xumi/target/release/xdl")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--resident", action="store_true",
                        help="measure resident Xumi and Scala parameter changes with fresh CLI controls")
    args = parser.parse_args()
    measure(args.out.resolve(), args.compiler.resolve(strict=True), args.pilot, args.resident)
