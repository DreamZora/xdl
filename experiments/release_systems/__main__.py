"""Run a full system layer on a frozen source checkout and the matching installed compiler."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

from ..stage7d.measure import digest, version
from ..stage72 import encode, require
from ..stage72fpga.__main__ import receipt

LAYERS = ("mcu", "npu", "fpga", "scale", "projects", "stream")


def identity(src, dist, orc):
    exe = dist/"kit/xdl"
    sha = digest(exe)
    package = receipt(dist/"report.json", sha)
    rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=src, text=True).strip()
    require(package["version"] == "1.0.0" and package["channel"] == "stable"
            and package["commit"] == rev and len(rev) == 64, "wrong release")
    require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=src), "unclean checkout")
    programs = dict(compiler=sha)
    if orc is not None:
        programs["orc"] = digest(orc)
        require(programs["orc"] != sha and version(orc, "--version") == "xdl 1.0.0", "wrong ORC")
    require(version(exe, "--version") == "xdl 1.0.0", "wrong installed version")
    return dict(package=package, programs=programs)


def execute(name, src, dist, out, orc):
    require((name == "projects") == bool(orc), "only projects needs --orc")
    before = identity(src, dist, orc)
    exe = dist/"kit/xdl"
    sha = before["programs"]["compiler"]
    env = dict(os.environ, XDL=str(exe), XDL_COMPILER=str(exe), XDL_EDITOR_COMPILER=str(exe))
    env.pop("PYTHONPATH", None)
    out.mkdir(parents=True, exist_ok=True)
    work = out/name

    def run(module, *args, stdout=None):
        cmd = [sys.executable, "-m", f"experiments.{module}", "--compiler", exe, *args]
        if stdout is not None:
            with stdout.open("xb") as stream:
                subprocess.run(cmd, env=env, cwd=src, check=True, stdout=stream)
        else:
            subprocess.run(cmd, env=env, cwd=src, check=True)

    if name in ("mcu", "npu"):
        run("stage72"+name, "--out", work, "--sha256", sha, "--static",
            *(["--jobs", "4"] if name == "mcu" else []))
    elif name == "fpga":
        run("stage72fpga", "--out", work, "--sha256", sha, "--report", dist/"report.json",
            "--ecp-root", env["XDL_ECP_ROOT"])
    elif name == "scale":
        work.mkdir()
        run("stage72scale", "--json", work/"results.json")
    elif name == "projects":
        run("stage82", "--orc", orc, "--out", work)
    elif name == "stream":
        work.mkdir()
        run("release_systems.stream", stdout=work/"raster.json")
        run("video", "--json", work/"video.json")
    require(identity(src, dist, orc) == before, "changed checkout, installation or compiler")
    with (work/"identity.json").open("xb") as stream:
        stream.write(encode(before))
    print("verified", name, sha)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layer", choices=LAYERS)
    for key in ("src", "dist", "out", "orc"):
        parser.add_argument("--"+key, type=Path, required=key != "orc")
    args = parser.parse_args()
    execute(args.layer, args.src.resolve(strict=True), args.dist.resolve(strict=True),
            args.out.resolve(), args.orc.resolve(strict=True) if args.orc else None)


if __name__ == "__main__":
    main()
