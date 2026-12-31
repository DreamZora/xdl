"""Launch each independent execution with the same explicitly selected xumi."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from ..stage7d.measure import version
from . import HERE, ROOT, digest, require, save, timed


def identity(program, development):
    segments = subprocess.check_output(["readelf", "-lW", program], text=True)
    dynamic = subprocess.check_output(["readelf", "-dW", program], text=True)
    static = "INTERP" not in segments and "(NEEDED)" not in dynamic
    require(static or development, "candidate must be static, development runs require --development")
    names = ["clang", "ld.lld-21", "llvm-readelf", "llvm-objcopy", "/usr/bin/time", sys.executable]
    tools = {}
    for name in names:
        path = Path(shutil.which(name))
        tools[Path(name).name] = dict(sha256=digest(path), version=version(path, "--version"))
    return dict(sha256=digest(program), static=static, version=version(program, "--version"),
                development=development, platform=platform.machine(), tools=tools)


def task(work, name, program, ecp_root):
    args = ["--compiler", program]
    env = dict(os.environ, XUMI=str(program), XUMI_COMPILER=str(program))
    modules = dict(short="stage72fpga.logical", machine="stage72fpga.logical",
                   hardware="stage72fpga.hardware", ecp="stage33a", ice="stage33b")
    if name == "ecp":
        env.update(XUMI_ECP_ROOT=str(ecp_root), PATH=str(ecp_root / "bin") + os.pathsep + env["PATH"])
        args.extend(["--work", work / name])
    else:
        args.extend(["--out", work / name])
        if name == "short":
            args.append("--quick")
    cost = timed(work, name, [sys.executable, "-m", "experiments."+modules[name], *args], env=env)
    print(name, round(cost["elapsed_ns"]/1e9, 3), "s", cost["peak_kib"], "KiB", flush=True)
    return cost


def run(work, program, root, quick=False, development=False):
    work.mkdir(parents=True, exist_ok=True)
    require(not any(work.iterdir()), "use an empty output directory")
    program = program.resolve(strict=True)
    binary = identity(program, development)
    source = {p.name: digest(p) for p in HERE.glob("*.py")}
    save(work / "invocation.json", dict(compiler=str(program), program=binary, harness=source,
                                         harness_git=version("git", "-C", ROOT, "rev-parse", "HEAD"),
                                         argv=sys.argv, ecp_root=str(root.resolve()),
                                         ice_root=os.environ.get("XUMI_ICE_ROOT", "/usr")))
    costs = {"short": task(work, "short", program, None)}
    if not quick:
        root = root.resolve(strict=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {pool.submit(task, work, name, program, root): name
                    for name in ("ecp", "hardware", "ice", "machine")}
            for job in as_completed(jobs):
                costs[jobs[job]] = job.result()
    require(binary == identity(program, development), "tools changed during qualification")
    save(work / "costs.json", costs)
