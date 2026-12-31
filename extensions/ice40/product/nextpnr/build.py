"""Build an isolated nextpnr-0.9 using already available upstream checkouts."""
import argparse
import os
from pathlib import Path
from subprocess import run

from xumi_tools.coverage import require
from .library import CHIP, NEXT, ICE, TIMING, emit, pinned


def revision(path, value):
    actual = run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True, check=True)
    require(actual.stdout.decode().strip() == value, f"wrong revision of {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nextpnr", required=True, type=Path)
    parser.add_argument("--icestorm", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="new directory for source copy and build")
    parser.add_argument("--prefix", type=Path, help="optional CMake dependency prefix")
    parser.add_argument("--jobs", default=4, type=int)
    args = parser.parse_args()
    require(args.jobs > 0, "invalid job count")
    revision(args.nextpnr, NEXT)
    revision(args.icestorm, ICE)
    base = args.out.resolve()
    base.mkdir(parents=True)
    src, build = base/"src", base/"build"
    root = Path(os.environ.get("XUMI_ICE_ROOT", "/usr")).resolve()
    data, chip = root/"share/fpga-icestorm/chipdb", root/"share/nextpnr"
    pinned(data/"timings_up5k.txt", TIMING)
    pinned(chip/"ice40/chipdb-5k.bin", CHIP)
    run(["git", "clone", "--quiet", "--no-hardlinks", "--no-checkout", args.nextpnr, src], check=True)
    run(["git", "checkout", "--quiet", "--detach", NEXT], cwd=src, check=True)
    patch = Path(__file__).resolve().with_name("up5k.patch")
    run(["git", "apply", "--unidiff-zero", patch], cwd=src, check=True)
    emit(args.icestorm, src/"ice40/up5k_dsp.inc")
    extra = [f"-DCMAKE_PREFIX_PATH={args.prefix.resolve()}"] if args.prefix else []
    run(["cmake", "-G", "Ninja", "-S", src, "-B", build, "-DARCH=ice40", "-DICE40_DEVICES=5k",
         "-DEXTERNAL_CHIPDB=ON", f"-DEXTERNAL_CHIPDB_ROOT={chip}", "-DUSE_IPO=OFF",
         "-DBUILD_PYTHON=OFF", f"-DICESTORM_INSTALL_PREFIX={root}", f"-DICEBOX_DATADIR={data}",
         "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_CXX_FLAGS_RELEASE=-O1 -DNDEBUG",
         "-DCMAKE_POLICY_VERSION_MINIMUM=3.5", *extra], check=True)
    run(["cmake", "--build", build, "--target", "nextpnr-ice40", "-j", str(args.jobs)], check=True)


if __name__ == "__main__":
    main()
