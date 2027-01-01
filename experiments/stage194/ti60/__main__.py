"""Validate digital behavior and Efinity comparison inputs; do not run vendor tools."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import save_report
from experiments.stage133bind.sandbox import isolate
from experiments.stage194.targets.common import Audit, check
from .ballmap import HERE, review
from .clock import exercise


def run(*args, status=0, cwd=None):
    proc = subprocess.run(args, cwd=cwd, text=True, capture_output=True, timeout=360)
    if proc.returncode != status:
        raise ValueError((args, proc.returncode, proc.stdout[-1000:], proc.stderr[-1000:]))
    return proc


def change(filename, old, new):
    source = filename.read_text()
    check(old, source.count(old), 1)
    return source.replace(old, new)


def clock_contract():
    # One numerical local-feedback example. No assumptions on legal encodings.
    def evaluate(post):
        vco = 25 * 64 * post
        post_mhz = vco // post
        output = post_mhz // 64
        check("output MHz", output, 25)
        check("post-divider MHz", post_mhz, 1600)
        if not (2200 <= vco <= 5500):
            check("VCO MHz", vco, "2200..5500")
        return dict(reference_mhz=25, pfd_mhz=25, vco_mhz=vco, pll_mhz=post_mhz, output_mhz=output)

    def check_sdc(text):
        active = [s for s in text.splitlines() if s.strip() and not s.startswith("#")]
        check("SDC", active, ["create_clock -name clk -period 40 [get_ports clk]"])

    audit = Audit()
    audit.reject("VCO MHz", 1600, evaluate, 1)
    sdc = HERE / "ti60.sdc"
    audit.reject("SDC", ["create_clock -name clk -period 40"],
                 check_sdc, change(sdc, " [get_ports clk]", ""))
    check_sdc(sdc.read_text())
    return dict(example=evaluate(2), rejected=audit.rejections)


def native(xumi, work):
    # The two sibling paths match the checked-in project. The host-side checker,
    # reference device spreadsheet and Icarus are not mounted in this namespace.
    (work / "eg4").mkdir()
    source = Path("eg4/yadan_blink.xum")
    shutil.copy(HERE.parent / source, work / source)
    inputs = work / "ti60"
    inputs.mkdir()
    for name in ("xumi.toml", "core.xumt", "core.xumb", "startup.xum", "startup.jsonl", "board.toml"):
        shutil.copy(HERE / name, inputs)
    exe = [*isolate(xumi, work), "/xumi"]
    project = [*exe, "project", "ti60/xumi.toml"]
    args = ["-P", "CLK_HZ=25000000", "-P", "BLINK_HZ=2", "--timing", "ti60/core.xumt"]
    negative = {}
    for name, cmd, error in (
        ("wrong_clock", [source, "--timing", "ti60/core.xumt", "--emit", "timing"], "E_TIMING_CONFLICT"),
        ("board_only", ["device", "check", "ti60"], "E_DEVICE_DATA"),
    ):
        result = run(*exe, *cmd, status=1)
        if result.stdout or error not in result.stderr:
            raise ValueError(result)
        negative[name] = result.stderr.strip()

    timing = json.loads(run(*project, "--emit", "timing").stdout)
    main, = timing["clocks"]
    rule, = timing["requirements"]
    check("clock", [main["port"], main["frequency_hz"], main["period_ns"], rule["expected_hz"]],
          ["clk", "25000000", "40", "25000000"])
    check("timing scope", [timing["level"], timing["sta"], timing["unconstrained_clocks"]],
          ["L0", "not_run", []])
    ir = json.loads(run(*project, "--emit", "ir").stdout)
    core = ir["definitions"][ir["top"]] if "definitions" in ir else ir
    domain, = core["domains"].values()
    reset = domain["reset"]
    check("reset", [reset["signal"], reset["mode"], reset["active_high"], reset["release_stages"]],
          ["key_n", "async_sync", False, 2])
    check("core", [domain["clock"], domain["edge"], core["signals"]["count"]["width"]],
          ["clk", "rising", 23])
    startup = [json.loads(line) for line in run(*exe, "ti60/startup.xum", "--sim",
                                               "ti60/startup.jsonl").stdout.splitlines()]
    check("truth", [row["after"] for row in startup[:-1]], [
        dict(pll_rst_n=r, run_n=n) for r, n in [(0, 0), (1, 0), (1, 1), (0, 0)]])
    check("vectors", startup[-1]["checked"], 4)
    bench = ["--test", "ti60/core.xumb"]
    for tag, old, new, tick in (
        ("inverted", "drive led = lit", "drive led = !lit", 0),
        ("early", "count == HALF - 1", "count == HALF - 2", 12_500_003),
    ):
        fault = tag + ".xum"
        save_report(work / fault, change(work / source, old, new))
        failed = json.loads(run(*exe, "bench", fault, *args, *bench, status=1).stdout)
        first = failed["first"]
        check(tag, [failed["status"], first["tick"], first["pin"], first["expected"], first["actual"]],
              ["failed", tick, "after.led", 0, 1])
        negative[tag] = first

    result = json.loads(run(*exe, "bench", source, *args, *bench).stdout)
    check("recovery", [result["status"], result["engine"], result["first"], result["steps"]],
          ["sampled", "interpreter", None, 37_500_011])
    check("phases", result["checks"], [2, 2, 6_249_999, 1, 1, 2, 6_249_999, 6_250_000, 1])
    run(*project, "--emit", "v", "--map", "-o", "divider.v")
    verified = json.loads(run(*project, "--verify-map", "divider.v.map.json", "--verify-v",
                              "divider.v").stdout)
    check("replayed artifacts", verified["verified"], ["map", "v"])
    run(*exe, "ti60/startup.xum", "--emit", "v", "-o", "startup.v")
    return dict(negative=negative, startup=startup, clock=main, unconstrained_io=timing["unconstrained_io"],
                reset=reset, steps=result["steps"], checks=result["checks"], engine=result["engine"],
                verified=verified["verified"])


def replay(exe, work):
    # Compile each broken connection with the same core RTL and stimuli.
    rtl = {}
    for tag, condition, diagnostic in (
        ("ignore_lock", "button_n", "edge 6249997: want 0 got 1"),
        ("ignore_button", "pll_locked", "button ignored"),
        ("restored", None, None),
    ):
        if condition:
            source = tag + ".xum"
            save_report(work / source, change(HERE / "startup.xum", "button_n & pll_locked", condition))
            run(*exe, source, "--emit", "v", "-o", tag + ".v")
        controller = tag + ".v" if condition else "startup.v"
        run("iverilog", "-g2012", "-s", "tb", "-o", tag, HERE / "tb.sv", HERE / "ti60.v",
            controller, "divider.v", cwd=work)
        result = run("vvp", tag, status=1 if diagnostic else 0, cwd=work)
        lines = result.stdout.splitlines()
        if diagnostic:
            if diagnostic not in result.stdout:
                raise ValueError(lines)
        else:
            check("restored", [s for s in lines if s.startswith("PASS ")],
                  ["PASS 6250000 working edges", "PASS 18750000 working edges", "PASS stopped-clock resets"])
        rtl[tag] = lines
    return rtl


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    report = dict(checkout=run("git", "rev-parse", "HEAD").stdout.strip(),
                  compiler=run(args.xumi, "--version").stdout.strip(),
                  iverilog=run("iverilog", "-V").stdout.splitlines()[0],
                  board_test="not_run", efinity="not_run", sta="not_run",
                  native_image="not_run", independent_readback="not_run")
    report["wiring"] = review()
    report["clock_contract"] = clock_contract()
    report["synthetic_clock"] = exercise(args.xumi, args.out)
    with TemporaryDirectory(prefix="ti60-") as tmp:
        work = Path(tmp)
        report["native"] = native(args.xumi, work)
        report["rtl"] = replay([*isolate(args.xumi, work), "/xumi"], work)
        for name in ("divider.v", "divider.v.map.json", "startup.v"):
            shutil.copy(work / name, args.out)
    save_report(args.out / "report.json", json.dumps(report, indent=2) + "\n")
    print("Ti60: checked both lamp assignments, native divider, lock and button resets")


if __name__ == "__main__":
    main()
