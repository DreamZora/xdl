"""Mount a single anonymous image and the explicit device declaration, offline."""
from argparse import ArgumentParser
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ...td.reports import require
from ...tdpins.compare import run

HERE = Path(__file__).resolve().parent


def decode(device, image, out, *, faults=False):
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    out.mkdir()
    command = ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
               "--ro-bind", device.resolve(strict=True), "/device.toml",
               "--ro-bind", image.resolve(strict=True), "/image.bit", "--chdir", "/tmp"]
    for path in (HERE/"decode.py", HERE/"evaluate.py", HERE.parents[1]/"td/frames.py"):
        command.extend(["--ro-bind", path, "/"+path.name])
    worker = "/evaluate.py"
    if faults:
        worker = "/faults.py"
        command.extend(["--ro-bind", HERE/"faults.py", worker])
    proc = run([*command, "/usr/bin/python3", "-SB", worker], out/"diagnostics.log")
    require(proc.returncode == 0, "offline readback; see diagnostics.log")
    save_report(out/"report.json", proc.stdout)
    return json.loads(proc.stdout)


def main():
    args = ArgumentParser(description=__doc__)
    for name in ("device", "image", "out"):
        args.add_argument("--"+name, type=Path, required=True)
    opts = args.parse_args()
    os.umask(0o077)
    decode(opts.device, opts.image, opts.out.resolve())


if __name__ == "__main__":
    main()
