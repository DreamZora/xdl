"""Build a disposable candidate, never patch or run cargo in the live tree."""
import argparse
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
PATCH = Path(__file__).with_name("front.patch")


def compiler(orc):
    folder = "widths-orc" if orc else "widths"
    return ROOT / "target" / "round2" / folder / "release" / "xumi"


def stage(work):
    for item in ("Cargo.toml", "Cargo.lock", "build.rs"):
        shutil.copy2(ROOT / item, work / item)
    for folder in ("src", "tests", "examples", "experiments/hierarchy_probe",
                   "experiments/stage6b/fixtures"):
        shutil.copytree(ROOT / folder, work / folder, ignore=shutil.ignore_patterns("__pycache__"))
    subprocess.run(["git", "apply", "--whitespace=error-all", PATCH], cwd=work, check=True)


def build(orc, check):
    result = compiler(orc)
    options = ["--locked", "--target-dir", result.parents[1]]
    if orc:
        options.extend(["--features", "llvm-orc"])
    with TemporaryDirectory(prefix="xumi-widths-") as tmp:
        work = Path(tmp)
        stage(work)

        def cargo(*args):
            subprocess.run(["cargo", *args], cwd=work, check=True)

        if check:
            cargo("fmt", "--check")
            cargo("test", *options, "--all-targets")
            cargo("clippy", *options, "--all-targets", "--", "-D", "warnings")
        cargo("build", *options, "--release", "--bin", "xumi")
    return result.resolve(strict=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orc", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    print(build(args.orc, args.check))
