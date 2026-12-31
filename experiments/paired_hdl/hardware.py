"""One source snapshot, one offline front end, the same RTL and gate checks."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns

from ..stage13.hardware import logic


FILES = {"xumi": "Trial.xum", "chisel": "chisel.scala",
         "spinal": "spinal.scala", "veryl": "Trial.veryl"}

PLUGINS = {"chisel": "chisel-plugin_2.13.18-7.17.0.jar",
           "spinal": "spinalhdl-idsl-plugin_2.13-1.15.1.jar"}

SYNTH = ("read_verilog -sv dut.sv; hierarchy -check -top Trial; "
         "synth -top Trial -flatten -noabc; scc -expect 0; check -assert; "
         "write_verilog -noattr net.v; write_json net.json")


class Rejected(Exception):
    """The submitted design could not be built or verified."""


def read_file(path):
    if path.is_symlink() or not path.is_file():
        raise Rejected(f"expected regular file {path.name}")
    return path.read_bytes()


def tools(xumi, cache):
    def exe(name):
        path = shutil.which(name)
        if path is None:
            raise FileNotFoundError(name)
        return Path(path).resolve()

    ivl = exe("iverilog").parents[1] / "lib/x86_64-linux-gnu/ivl"
    paths = {"/xumi": xumi, "/jdk": exe("java").parents[1],
             "/chisel": cache / "chisel/lib", "/firtool": cache / "chisel/bin/firtool",
             "/spinal": cache / "spinal/jars", "/veryl": cache / "veryl/bin/veryl",
             "/eda/bin/iverilog": exe("iverilog"), "/eda/bin/vvp": exe("vvp"),
             "/eda/x86_64-linux-gnu/ivl": ivl, "/eda/bin/yosys": exe("yosys"),
             "/eda/share/yosys": exe("yosys").parents[1] / "share/yosys"}
    for name, jar in PLUGINS.items():
        (paths["/" + name] / jar).resolve(strict=True)
    return {dest: str(path.resolve(strict=True)) for dest, path in paths.items()}


class Sandbox:
    """No network, inherited tool settings, other designs, or test vectors in elaboration."""
    def __init__(self, paths, work, log, frontend):
        self.log = log
        self.prefix = [
            "bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--setenv", "HOME", "/tmp", "--setenv", "LANG", "C.UTF-8",
            "--setenv", "PATH", "/bin:/eda/bin", "--setenv", "RAYON_NUM_THREADS", "2",
            "--ro-bind", "/lib64", "/lib64", "--ro-bind", "/lib", "/lib",
            "--ro-bind", "/usr/lib", "/usr/lib", "--ro-bind", "/bin/sh", "/bin/sh",
            "--bind", work, "/work", "--chdir", "/work",
        ]
        for dest, path in paths.items():
            if dest.startswith("/eda/") != frontend:
                self.prefix.extend(["--ro-bind", path, dest])

    def run(self, *args, timeout=60):
        begin = monotonic_ns()
        try:
            proc = subprocess.run([*self.prefix, *args], stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            self.log.append(dict(op=args[0], wait_ns=monotonic_ns() - begin, exit="timeout",
                                 raw=len(exc.stdout or b"") + len(exc.stderr or b"")))
            raise Rejected(f"{args[0]}: timeout") from exc
        self.log.append(dict(op=args[0], wait_ns=monotonic_ns() - begin, exit=proc.returncode,
                             raw=len(proc.stdout) + len(proc.stderr)))
        if proc.returncode:
            text = (proc.stdout + proc.stderr).decode(errors="replace").strip()
            raise Rejected(f"{args[0]} exit {proc.returncode}: {text[:1600]}")
        return proc.stdout


def scala(box, work, lang, cases):
    cp = f"/{lang}/*"
    chisel = lang == "chisel"
    body = []
    for i, case in enumerate(cases):
        args = ", ".join(str(x).lower() for x in case["params"].values())
        if chisel:
            body.append(f'java.nio.file.Files.writeString(java.nio.file.Path.of("{i}.fir"), '
                        f'circt.stage.ChiselStage.emitCHIRRTL(new Trial({args})))')
        else:
            body.append(f'spinal.core.SpinalConfig(targetDirectory = ".", netlistFileName = "{i}.sv", '
                        f'headerWithRepoHash = false).generateSystemVerilog(new Trial({args}))')
    (work / "Emit.scala").write_text("object Emit { def main(args: Array[String]): Unit = {\n"
                                     + "\n".join(body) + "\n} }\n")
    java = ["/jdk/bin/java", "-XX:ActiveProcessorCount=2", "-Xmx768m", "-cp"]
    box.run(*java, cp, "scala.tools.nsc.Main", "-cp", cp,
            f"-Xplugin:/{lang}/{PLUGINS[lang]}", "Trial.scala", "Emit.scala")
    box.run(*java, f".:{cp}", "Emit")
    if chisel:
        for i in range(len(cases)):
            box.run("/firtool", f"{i}.fir", "--num-threads=2", "--disable-all-randomization",
                    "--default-layer-specialization=disable",
                    "--lowering-options=disallowPackedArrays,disallowLocalVariables", "-o", f"{i}.sv")
    return [read_file(work / f"{i}.sv") for i in range(len(cases))]


def emit(paths, lang, source, cases, log):
    if lang in PLUGINS:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "Trial.scala").write_bytes(source)
            return scala(Sandbox(paths, work, log, True), work, lang, cases)
    results = []
    for case in cases:
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            box = Sandbox(paths, work, log, True)
            name = FILES[lang]
            (work / name).write_bytes(source)
            values = [f"{k}={str(v).lower()}" for k, v in case["params"].items()]
            if lang == "xumi":
                args = [part for value in values for part in ("-P", value)]
                results.append(box.run("/xumi", name, *args, "--emit", "sv"))
            else:
                (work / "Veryl.toml").write_text(
                    '[project]\nname = "paired"\nversion = "0.1.0"\n'
                    "[build]\nomit_project_prefix = true\nexclude_std = true\n"
                    "[properties]\n" + "\n".join(values) + "\n")
                box.run("/veryl", "build", "--out-dir", "out")
                results.append(read_file(work / "out/Trial.sv"))
    return results


def observe(paths, case, sv, bench, log):
    result = dict(tb=case["tb"], compiled=False, ok=False)
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        box = Sandbox(paths, work, log, False)
        (work / "dut.sv").write_bytes(sv)
        (work / "tb.sv").write_bytes(bench)
        try:
            box.run("iverilog", "-g2012", "-s", "Trial", "-tnull", "dut.sv")
            box.run("yosys", "-q", "-p", SYNTH)
            module = json.loads((work / "net.json").read_bytes())["modules"]["Trial"]
            ports = {k: [p["direction"], len(p["bits"])] for k, p in module["ports"].items()}
            result["ports"] = ports
            if "ports" in case and ports != case["ports"]:
                raise Rejected("port names, directions or widths changed")
            try:
                cost = logic({"ports": {}, "cells": module["cells"]})
            except (KeyError, ValueError, RecursionError) as exc:
                raise Rejected(f"unsupported mapped hardware: {exc}") from exc
            result["cost"] = cost
            low, high = case["state"]
            result["budget"] = (low <= cost["flops"] <= high
                                and cost["combinational"] <= case.get("comb_max", float("inf"))
                                and cost["depth"] <= case.get("depth_max", float("inf")))
            for name in ("dut.sv", "net.v"):
                box.run("iverilog", "-g2012", "-s", "tb", "-o", "sim", name, "tb.sv")
                result["compiled"] = True
                try:
                    trace = box.run("vvp", "sim", timeout=10)
                    if trace.splitlines().count(b"PASS") != 1:
                        raise Rejected("expected one PASS line")
                    result[name] = True
                except Rejected as exc:
                    result[name] = False
                    result.setdefault("error", f"{name}: {exc}")
            if not result["budget"]:
                result.setdefault("error", f"hardware budget exceeded: {cost}")
            result["ok"] = result["budget"] and result["dut.sv"] and result["net.v"]
        except Rejected as exc:
            result.update(error=str(exc), compiled=False)
    return result


def evaluate(paths, lang, source, folder, cases):
    log = []
    try:
        designs = emit(paths, lang, source, cases, log)
    except Rejected as exc:
        return dict(compiled=False, ok=False, tools=log, error=str(exc))
    checks = [observe(paths, case, sv, (folder / case["tb"]).read_bytes(), log)
              for case, sv in zip(cases, designs, strict=True)]
    return dict(compiled=all(c["compiled"] for c in checks),
                ok=all(c["ok"] for c in checks), cases=checks, tools=log)
