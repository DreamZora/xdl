"""Exercise relocation using only the explicitly shipped packages and generic host."""
import json
import os
from pathlib import Path
from shutil import copyfile, copytree, ignore_patterns
import subprocess
import sys

from ..stage39b.shared import require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PACKAGES = ROOT/"extensions"/"ice40"
RAM = Path("vendor files")/"memory"
IO = Path("devices")/"pin adapter"
LOCK = "extensions.lock"


def launch(root, *args, code=0, error=None, reverse=False):
    paths = (RAM, IO) if reverse else (IO, RAM)
    cmd = [sys.executable, "-S", "-m", "xumi_tools", "extensions",
           *[x for p in paths for x in ("--extension", p)], *args]
    env = dict(os.environ, PYTHONPATH=str(root/"private host"), PYTHONSAFEPATH="1",
               PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    proc = subprocess.run(cmd, cwd=root, env=env, capture_output=True, text=True, timeout=420)
    require(proc.returncode == code, f"{cmd}: {proc.returncode} {proc.stderr[-1000:]}")
    if error:
        require(error in proc.stderr and not proc.stdout, f"expected {error}: {proc.stderr[-500:]}")
        return error
    require(not proc.stderr, proc.stderr[-500:])
    return json.loads(proc.stdout)


def execute(root, tool, *args, **kwargs):
    return launch(root, "--locked", LOCK, "--run", tool, "--", *args, **kwargs)


def install(out):
    root = out/"local workspace"
    host = root/"private host"/"xumi_tools"
    host.mkdir(parents=True)
    for file in ("__init__.py", "__main__.py", "ir.py", "notices.py"):
        copyfile(ROOT/"xumi_tools"/file, host/file)
    for name in ("project", "extensions", "mapping"):
        copytree(ROOT/"xumi_tools"/name, host/name, ignore=ignore_patterns("__pycache__"))
    for source, target in (("ram", RAM), ("io", IO)):
        copytree(PACKAGES/source, root/target, ignore=ignore_patterns("__pycache__"))
    record = launch(root, "--write-lock", LOCK)
    moved = out/"other layout"
    root.rename(moved)
    require(launch(moved, "--locked", LOCK, reverse=True) == record, "relocation or order dependency")
    require(not (moved/"private host"/"xumi_tools"/"iceio").exists() and set(record["packages"]) == {"ice40.ram", "ice40.io"},
            "unexpected built-in or package")
    return moved, record
