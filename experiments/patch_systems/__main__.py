"""Run a frozen installation, assemble matched old/new results, or audit the archive."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from ..patchkit import PACKAGE, VERSION, verify
from ..release_systems.stream import replay as raster
from ..stage7d.measure import version
from ..stage72 import digest, encode, require
from ..stage72fpga.__main__ import receipt
from ..stage74systems import build
from ..stage83systems import read
from . import DRIVERS, HERE, REFERENCE, audit, runner, validate
from .replay import replay


def identity(kit, revision):
    program = kit/"kit/xdl"
    sha = digest(program.read_bytes())
    data = read(kit/"report.json")
    if revision is None:
        package = receipt(kit/"report.json", sha)
        require(package == read(REFERENCE/"identity.json")["package"], "not the 1.0.0 installation")
    else:
        package = {k: data[k] for k in ("commit", "version", "compiler", "channel", "sha256")}
        require(package["commit"] == revision and package["channel"] == "stable"
                and package["version"] == VERSION and package["compiler"] == sha, "wrong release")
        files = verify((kit/PACKAGE).read_bytes(), package["sha256"], revision)
        require(files["xdl"] == program.read_bytes(), "not the packaged program")
    binary = subprocess.check_output(["readelf", "-W", "-l", "-d", program])
    require(b"NEEDED" not in binary and b"INTERP" not in binary
            and version(program, "--version") == "xdl "+package["version"], "not the static program")
    return package


def run(kit, revision, out):
    exe = kit/"kit/xdl"
    package = identity(kit, revision)
    harness = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=HERE, text=True).strip()
    drivers = runner(harness)

    def unchanged():
        require(drivers == {k: digest((HERE.parent/k).read_bytes()) for k in DRIVERS},
                "uncommitted or changed drivers")

    unchanged()
    out.mkdir(parents=True)
    (out/"start.json").write_bytes(encode(package))
    scale = out/"scale.json"
    args = [sys.executable, "-m", "experiments.stage72scale", "--compiler", exe, "--json", scale]
    with ThreadPoolExecutor(max_workers=1) as pool:
        sizes = pool.submit(subprocess.run, args, cwd=HERE.parents[1], check=True)
        results = {}
        with TemporaryDirectory() as work:
            projects = build(Path(work), exe, full=True, before=True)
            for name, project in projects.items():
                results[name] = replay(name, project, exe)
                (out/(name+".json")).write_bytes(encode(results[name]))
                print(name, "seven requests", results[name]["cli"]["injected"], flush=True)
        with TemporaryDirectory() as work:
            video = raster(exe, Path(work))
            (out/"video.json").write_bytes(encode(video))
            print("video", video["samples"], "samples", flush=True)
        sizes.result()
    unchanged()
    require(identity(kit, revision) == package, "installation changed")
    data = dict(package=package, harness=harness, runner=drivers, cases=results,
                scale=read(scale), video=video)
    validate(data)
    (out/"complete.json").write_bytes(encode(data))
    print("verified", package["version"], package["compiler"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode")
    execute = commands.add_parser("run")
    execute.add_argument("--dist", type=Path, required=True)
    execute.add_argument("--revision", help="trusted 1.0.1 commit, omit only for the old release")
    execute.add_argument("--out", type=Path, required=True)
    pack = commands.add_parser("pair")
    for k in ("old", "new", "archive"):
        pack.add_argument("--"+k, type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "run":
        run(args.dist.resolve(strict=True), args.revision, args.out.resolve())
        return
    folder = HERE/"results"
    if args.mode == "pair":
        folder = args.archive
        folder.mkdir(parents=True)
        for key, source in (("old", args.old), ("new", args.new)):
            data = (source/"complete.json").read_bytes()
            (folder/(key+".json.gz")).write_bytes(gzip.compress(data, mtime=0))
        (folder/"summary.json").write_bytes(encode(audit(folder)))
    report = audit(folder)
    require(report == read(folder/"summary.json"), "stale summary")
    print("verified", report["old"]["compiler"], report["new"]["compiler"])


if __name__ == "__main__":
    main()
