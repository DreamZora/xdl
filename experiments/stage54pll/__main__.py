"""Run the PLL package as an external client with no experiment modules installed."""
import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from .audit import HERE, check, verify

ROOT = HERE.parents[1]


def setup(tmp, compiler):
    install = tmp/"client tools"
    (install/"xumi_tools/extensions").mkdir(parents=True)
    for directory in ("xumi_tools", "xumi_tools/extensions"):
        for file in ("__init__.py","__main__.py"):
            shutil.copyfile(ROOT/directory/file, install/directory/file)
    shutil.copy(compiler, install/"xumi")
    pkg = tmp/"my local pll"
    shutil.copytree(ROOT/"extensions/lab/pll", pkg, ignore=shutil.ignore_patterns("__pycache__"))
    project = tmp/"my project"
    shutil.copytree(ROOT/"examples/stage54pll", project/"pll tests")
    (project/"stage9b").mkdir()
    for f in ("FastToggle.xum", "SampleTop.xum", "SampleReg.xum"):
        shutil.copyfile(ROOT/"examples/stage9b"/f, project/"stage9b"/f)
    return project, pkg, install


def invoke(project, pkg, install, *args, error=None):
    command = [sys.executable, "-m", "xumi_tools", "extensions", "--extension",
               os.path.relpath(pkg, project), *args]
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(install))
    p = subprocess.run(command, cwd=project, text=True, capture_output=True, timeout=60, env=env)
    if error is not None:
        check(p.returncode == 2 and error in p.stderr and not p.stdout,
              f"expected {error} but got {p.returncode}: {p.stderr[:350]}")
        return error
    check(p.returncode == 0 and not p.stderr, f"invoke failed {p.stderr[:350]}")
    return json.loads(p.stdout)


def sta_faults(pkg, output, result):
    # The public command checked its own SDC. Re-read deliberate wiring and
    # constraint faults through the same OpenSTA reader, preserving the raw files.
    spec = spec_from_file_location("lab_pll", pkg/"adapter.py")
    adapter = module_from_spec(spec)
    spec.loader.exec_module(adapter)
    _, pll = adapter.settings(output.parent/"pll tests/project.toml")
    faults = {}
    for name, file, old, new, error in (
        ("wrong_pin", "clocks.sdc", "pll/FAST", "pll/LOCK", "E_CLOCK_BINDING"),
        ("wrong_sink", "pins.v", ".clk(fast)", ".clk(clk)", "E_PIN_BINDING"),
        ("wrong_report", "clocks.sdc", "-multiply_by 4", "-multiply_by 2", "E_CLOCK_REPORT"),
        ("extra_clock", "clocks.sdc", "[get_pins pll/FAST]", "[get_pins pll/FAST]\n"
         "create_generated_clock -name extra -source [get_ports clk] -multiply_by 4 [get_pins pll/LOCK]",
         "E_CLOCK_COUNT"),
    ):
        work = output.parent/name
        work.mkdir()
        for f in ("clocks.sdc","pins.v","pins.lib"):
            shutil.copy(output/f,work/f)
        path = work/file
        text = path.read_text()
        check(text.count(old) == 1, name)
        path.write_text(text.replace(old,new))
        try:
            adapter.readback(work, shutil.which("sta"), pll, result["pair"])
        except ValueError as exc:
            check(error in str(exc) and (work/"actual.sdc").is_file(), f"{name}: {exc}")
            faults[name] = error
        else:
            raise ValueError(name+" accepted")
    return faults


def exercise(tmp, compiler):
    project,pkg,install = setup(tmp, compiler)
    def cli(*args, error=None):
        return invoke(project,pkg,install,*args,error=error)

    def run(file="project", *flags, locked=False, error=None):
        lock = ["--locked", "lock.json"] if locked else []
        return cli(*lock, "--run", "lab.pll:verify", "--", f"pll tests/{file}.toml",
                   "--compiler", "../client tools/xumi", *flags, error=error)

    lock = cli("--write-lock", "lock.json")
    first = run("project","--out","evidence",locked=True)
    second = run("double",locked=True)
    rejected = sta_faults(pkg,project/"evidence",first)
    cfg = project/"pll tests/project.toml"
    source = cfg.read_text()
    assignment = source[source.index("[[derived]]"):source.index("[simulation]")]
    for name, old, new, reason in (
        ("device", "lab.synthetic", "elsewhere", "E_DEVICE"),
        ("port", 'clock = "clk"', 'clock = "unrelated"', "E_CLOCK_SOURCE"),
        ("relation", '"multiply"', '"divide"', "E_RELATION"),
        ("phase", "phase_deg = 0", "phase_deg = 90", "E_RELATION"),
        ("owner", '"adapter"', '"both"', "E_CLOCK_OWNER"),
        ("zero", "multiply = 4", "multiply = 0", "E_PARAMETER"),
        ("max", "multiply = 4", "multiply = 9", "E_PARAMETER"),
        ("rate", "200000000", "199999999", "E_RATE"),
        ("duplicate", assignment, assignment*2, "E_CLOCK_COUNT"),
        ("stop", "gap_cycles = 3", "gap_cycles = 0", "E_STIMULUS"),
        ("sink_sample", "0101010101010101", "1101010101010101", "E_EVENT SINK 1"),
    ):
        cfg.write_text(source.replace(old,new,1))
        rejected[name] = run(error=reason)
    cfg.write_text(source)
    board = project/"stage9b/SampleTop.xum"
    prior = board.read_text()
    board.write_text(prior.replace("20ns","10ns"))
    rejected["board"] = run(error="E_INPUT_CLOCK")
    board.write_text(prior)
    sink = project/"stage9b/FastToggle.xum"
    prior = sink.read_text()
    sink.write_text(prior.replace("@period(5ns)", "").replace(
        "    sync", "    timing clock clk = period(5ns, rise = 0ns, fall = 2ns)\n    sync"))
    rejected["duty"] = run(error="E_WAVEFORM")
    sink.write_text(prior.replace("rising(clk)", "falling(clk)"))
    rejected["probe_edge"] = run(error="E_PROBE_DOMAIN")
    sink.write_text(prior)

    model = pkg/"LabPll.sv"
    prior = model.read_text()
    model.unlink()
    rejected["missing"] = run(error="E_EXTENSION")
    model.write_text(prior.replace("FAST = 1;", "if ($time == 55000) #1; FAST = 1;"))
    rejected["stale"] = run(locked=True, error="changed extension lock")
    rejected["late"] = run(error="E_EVENT RISE 2")
    model.write_text(prior.replace("endmodule", "initial begin #154000 FAST=1; #5 FAST=0; end\nendmodule"))
    rejected["extra"] = run(error="E_EVENT RISE 17")
    model.write_text(prior.replace("LOCK = 0;", "LOCK = 1;"))
    rejected["no_unlock"] = run(error="E_EVENT LOCK 2")
    model.write_text(prior)
    check(run(locked=True) == first, "failed to restore clean behavior")
    return dict(lock=lock, historical=first, independent=second, rejected=rejected, restored=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, required=True)
    cli.add_argument("--compare", action="store_true")
    args = cli.parse_args()
    with TemporaryDirectory(prefix="isolated PLL ") as directory:
        result = exercise(Path(directory),args.compiler.resolve(strict=True))
    verify(result)
    if args.compare:
        prior = json.loads((HERE/"results.json").read_bytes())
        for key in ("historical","independent"):
            prior[key]["compiler"] = result[key]["compiler"]
        check(result == prior, "PLL evidence changed")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
