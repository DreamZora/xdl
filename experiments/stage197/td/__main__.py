"""One private, offline TD batch sample. See docs/stage-197-td.md."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from time import monotonic_ns

from ...evidence_output import save_report
from .reports import Rejected, inspect, phases, require

HERE = Path(__file__).resolve().parent
STRATEGIES = {
    "default": ("Default_Synthesis_Strategy", "Default_PhysicalDesign_Strategy"),
    "area": ("AreaOptimize", "Default_PhysicalDesign_Strategy"),
    "timing": ("LogicLevelOptimize", "TimingHigh"),
    "runtime": ("RuntimeOptimize", "RuntimeOptimize"),
}
BOX = ["bwrap", "--die-with-parent", "--new-session", "--unshare-all", "--unshare-user",
       "--disable-userns", "--clearenv", "--hostname", "offline", "--tmpfs", "/tmp",
       "--dir", "/tmp/home", "--setenv", "HOME", "/tmp/home", "--setenv", "LANG", "C",
       "--setenv", "PATH", "/usr/bin:/bin", "--dev", "/dev", "--proc", "/proc"]


def execute(out, sample, name, mounts, command, deadline):
    """Measure inside the PID namespace: host wait4 only sees bwrap overhead."""
    left = (deadline - monotonic_ns()) / 1e9
    if left <= 0:
        raise Rejected("timeout")
    clock = ["/time", "-o", "/work/usage.tsv", "-f", "%U\t%S\t%M"]
    args = ["timeout", "--kill-after=3", f"{left:.6f}", *BOX, *mounts,
            "--ro-bind", "/usr/bin/time", "/time", *clock, *command]
    with (out / (name + ".log")).open("xb") as log:
        start = monotonic_ns()
        code = subprocess.run(args, env={"PATH": "/usr/bin:/bin", "LANG": "C"},
                              stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT).returncode
        wall = monotonic_ns() - start
    step = dict(name=name, argv=command, wall_ns=wall, exit_code=code, timeout=code == 124)
    sample["steps"].append(step)
    usage = out / name / "usage.tsv"
    if usage.is_file():
        match = re.search(r"^([\d.]+)\t([\d.]+)\t(\d+)$", usage.read_text(), re.M)
        if match:
            step.update(user_s=float(match[1]), system_s=float(match[2]), peak_kib=int(match[3]))
    require(code or "peak_kib" in step, "missing process measurements")
    return code


def inputs(args, sample, work, deadline):
    top = sample["case"]["top"]
    src = args.out / "inputs"
    src.mkdir()
    # This independent pin fixture is checked again against TD's actual routed IO.
    pins = {"clk": ("INPUT", "P34"), "key_n": ("INPUT", "P50")}
    if top == "yadan_blink":
        pins["led"] = ("OUTPUT", "P23")
    else:
        pins.update(rx=("INPUT", "P54"), tx=("OUTPUT", "P52"))
    if args.case == "hand_blink":
        shutil.copyfile(HERE / "hand_blink.v", src / "top.v")
    else:
        board = args.source_root / "experiments/stage194/eg4"
        for suffix in (".xum", ".xumt", ".pins.json"):
            shutil.copyfile(board / (top + suffix), src / (top + suffix))
        shutil.copyfile(board / "yadan.json", src / "yadan.json")
        spec = json.loads((src / "yadan.json").read_text())
        require(spec["part"] == "EG4S20NG88" and spec["package"] == "QFN88"
                and spec["board"] == "YADAN v1.0.1" and spec["reserved"]["P8"] == "DONE", "board identity")
        native = json.loads((src / (top + ".pins.json")).read_text())
        require(native == dict(part=spec["part"], package=spec["package"],
                               pins={name: pin for name, (_, pin) in pins.items()}), "native pin constraints")
        for port, (_, pin) in pins.items():
            binding = spec["bindings"][port]
            require(binding["pin"] == pin and spec["vccio_mv"][str(binding["bank"])] == 3300, "board pins")
        require(spec["bindings"]["clk"]["frequency_hz"] == 24_000_000 and
                re.search(r"^\s*clock clk = 24MHz\s*$", (src / (top + ".xumt")).read_text(), re.M), "board clock")
        command = ["/xumi", top + ".xum", "--timing", top + ".xumt"]
        if top == "yadan_monitor":
            shutil.copyfile(args.source_root / "examples/r8/SerialTx.xum", src / "SerialTx.xum")
            command += ["--lib", "SerialTx.xum"]
        command += ["--emit", "v", "-o", "/work/top.v"]
        rtl = args.out / "xumi"
        rtl.mkdir()
        mounts = ["--ro-bind", args.xumi, "/xumi", "--ro-bind", src, "/src",
                  "--bind", rtl, "/work", "--chdir", "/src"]
        for lib in ("libgcc_s.so.1", "libc.so.6", "libm.so.6", "ld-linux-x86-64.so.2"):
            target = "/lib64/" if lib.startswith("ld-") else "/lib/x86_64-linux-gnu/"
            mounts += ["--ro-bind", "/lib/x86_64-linux-gnu/" + lib, target + lib]
        code = execute(args.out, sample, "xumi", mounts, command, deadline)
        require(code == 0, "timeout" if code == 124 else "xumi_failed")
        shutil.copyfile(rtl / "top.v", src / "top.v")
    adc = ""
    for port, (_, pin) in pins.items():
        # Keep the first RX synchronizer register visible beside the second one.
        pack = " PACKREG=OFF;" if port == "rx" else ""
        adc += f"set_pin_assignment {{{port}}} {{LOCATION={pin}; IOSTANDARD=LVCMOS33;{pack}}}\n"
    save_report(src / "top.adc", adc)
    save_report(src / "top.sdc", "create_clock -name clk -period 41.666666 [get_ports {clk}]\n")
    shutil.copyfile(HERE / "flow.tcl", src / "flow.tcl")
    mounts = ["--bind", work, "/work", "--chdir", "/work"]
    for name in ("top.v", "top.adc", "top.sdc", "flow.tcl"):
        mounts += ["--ro-bind", src / name, "/work/" + name]
    return mounts, {name: (*spec, "LVCMOS33") for name, spec in pins.items()}


def collect(args, sample, start):
    deadline = start + 180_000_000_000
    require((args.td_root / "bin/td.sh").is_file() and
            (args.td_root / "arch/eagle_s20.db").is_file(), "missing_td")
    require(args.license_dir.is_dir(), "missing_license_directory")
    work = args.out / "td"
    work.mkdir()
    mounts, pins = inputs(args, sample, work, deadline)
    mounts += ["--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
               "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
               "--ro-bind", args.td_root, "/opt/td",
               "--ro-bind", args.license_dir, "/opt/td/license"]
    for key in ("grade", "seed", "syn", "phy", "top"):
        mounts += ["--setenv", "MODEL" if key == "top" else key.upper(), str(sample["case"][key])]
    code = execute(args.out, sample, "td", mounts, ["/opt/td/bin/td.sh", "-b", "flow.tcl"], deadline)
    sample["elapsed_ns"] = monotonic_ns() - start
    log = (args.out / "td.log").read_text(errors="replace")
    sample["diagnostics"] = sorted(set(re.findall(r"^([A-Z]{3}-\d+) (?:ERROR|WARNING):", log, re.M)))
    phases(work, sample)
    require(code != 124, "timeout")
    require(code == 0, "td_failed" if "unfinished" in sample else "startup_failed")
    inspect(work, sample, pins, log)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--td-root", type=Path, required=True)
    parser.add_argument("--license-dir", type=Path, required=True)
    parser.add_argument("--grade", required=True)
    parser.add_argument("--case", choices=("hand_blink", "yadan_blink", "yadan_monitor"), required=True)
    parser.add_argument("--strategy", choices=STRATEGIES, required=True)
    parser.add_argument("--seed", type=int, choices=(1, 7, 41), required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--xumi", type=Path)
    parser.add_argument("--xumi-revision")
    args = parser.parse_args()
    if args.case != "hand_blink":
        revision = re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", args.xumi_revision or "")
        if not (args.source_root and args.xumi and revision):
            parser.error("supply --source-root, --xumi and full --xumi-revision for the exported designs")
    if not re.fullmatch(r"NA|[0-9]{1,3}", args.grade):
        parser.error("invalid speed grade")
    if any(args.out.resolve().is_relative_to(p.resolve()) for p in (args.td_root, args.license_dir)):
        parser.error("outputs must be separate from the mounted installation and authorization")
    os.umask(0o077)
    try:
        args.out.mkdir()
    except OSError:
        parser.error("--out must be a new directory under an existing private parent")
    syn, phy = STRATEGIES[args.strategy]
    case = dict(design=args.case, top="yadan_blink" if args.case == "hand_blink" else args.case,
                device="EG4S20NG88", grade=args.grade, strategy=args.strategy, syn=syn, phy=phy,
                seed=args.seed, xumi_revision=args.xumi_revision, cpus=sorted(os.sched_getaffinity(0)))
    sample = dict(case=case, started_utc=datetime.now(timezone.utc).isoformat(), steps=[],
                  comparison="noncomparable", decode="not_run", board="not_run",
                  timing_signoff="incomplete", license_wait="not_isolated")
    start = monotonic_ns()
    try:
        collect(args, sample, start)
        sample["status"] = "collected"
    except Rejected as error:
        sample["status"] = str(error)
    except (KeyError, ValueError, TypeError):
        sample["status"] = "malformed_input_or_report"
    except OSError as error:
        sample["status"] = "io_error"
        sample["errno"] = error.errno
    sample.setdefault("elapsed_ns", monotonic_ns() - start)
    save_report(args.out / "sample.json", json.dumps(sample, indent=2) + "\n")
    print(args.case, args.strategy, args.seed, sample["status"], sample["comparison"])
    return int(sample["status"] != "collected")


if __name__ == "__main__":
    raise SystemExit(main())
