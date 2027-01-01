"""Host-only preparation of a relocatable Xumi installation for CCGM1A1."""
import os
from pathlib import Path
import shutil
import subprocess

from experiments.stage135packages.isolate import runtimes

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "extensions/gatemate/ccgm1a1"


def sandbox(xumi, work, helper):
    """Return the isolated Xumi launcher and physical arguments shared by 181 and 183.

    Provide an empty, writable, external directory. Explicitly choose the design,
    CCF and digital testbench in the caller. Build the native adapter on the host.
    """
    xumi, work, helper = map(Path.absolute, map(Path, (xumi, work, helper)))
    if ROOT in work.parents:
        raise ValueError("use an independent directory outside the repository")
    package = shutil.copytree(PACKAGE, work / "package")
    if not helper.exists():
        subprocess.run(["g++", "-std=c++17", "-O2", "-Wall", "-Wextra",
                        package / "restore.cpp", "-o", helper], check=True, timeout=180)
    gm = Path(os.environ["XUMI_GM_ROOT"]).resolve(strict=True)
    tools = {"yosys": Path("/usr/bin/yosys"), "nextpnr": gm / "bin/nextpnr-himbaechel",
             "gmpack": gm / "bin/gmpack", "gmunpack": gm / "bin/gmunpack", "gmrestore": helper,
             "iverilog": Path("/usr/bin/iverilog"), "vvp": Path("/usr/bin/vvp")}
    model = Path("/usr/share/yosys/gatemate/cells_sim.v")
    db = gm / "share/nextpnr/himbaechel/gatemate/chipdb-CCGM1A1.bin"

    # Expose Icarus subprocesses and the adjacent ABC binary but not /usr/bin.
    # Include only the base Yosys techlibs and the target's own cell library.
    ivl = Path("/usr/lib/x86_64-linux-gnu/ivl")
    executables = {xumi, *tools.values(), Path("/bin/sh"), Path("/usr/bin/yosys-abc")}
    files = executables | runtimes([*executables, *(ivl / item for item in
                                  ("ivl", "ivlpp", "vvp.tgt", "system.vpi"))])
    files.update({ivl, Path("/usr/share/tcltk/tcl8.6"), model.parent})
    files.update(item for item in model.parent.parent.iterdir()
                 if item.suffix in (".v", ".vh", ".lib", ".txt"))
    cmd = ["bwrap", "--die-with-parent", "--unshare-all", "--clearenv",
           "--setenv", "PATH", "/usr/bin:/bin", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for path in sorted(files):
        cmd.extend(["--ro-bind", path, path])
    cmd.extend(["--ro-bind", ivl, "/usr/x86_64-linux-gnu/ivl",
                "--bind", work, work, "--chdir", work, xumi])

    lock = work / "task.lock"
    subprocess.run([*cmd, "extensions", "--extension", package, "--write-lock", lock],
                   stdout=subprocess.DEVNULL, check=True, timeout=30)
    args = ["gatemate.ccgm1a1:route", "--extension", package, "--locked", lock,
            "--part", "CCGM1A1", "--package", "FBGA324", "--require", "timing",
            "--require", "roundtrip", "--require", "mapped_replay", "--require", "routed_replay",
            "--require", "decoded_replay"]
    for name, path in tools.items():
        args.extend(["--tool", f"{name}={path}"])
    for key, source in (("db", db), ("model", model), ("cpe", gm / "cpesim.v")):
        local = shutil.copyfile(source, work / source.name)
        args.extend(["--input", f"{key}={local}"])
    return cmd, args
