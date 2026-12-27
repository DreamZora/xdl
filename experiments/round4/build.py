"""Build the unchanged F15 experiment on the source revision it was written for."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from . import HERE

REVISION = "f9ac24cc7581e9f9f94f2943baaccdf348677537ef604cc94a03ed03660127ce"


def build(orc=False):
    root = HERE.parents[1]
    output = root / "target/round4" / ("widths-orc" if orc else "widths")
    with TemporaryDirectory() as tmp:
        source = Path(tmp)
        patch = "experiments/round2/widths/front.patch"
        files = subprocess.check_output(
            ["git", "archive", REVISION, "Cargo.toml", "Cargo.lock", "build.rs", "src", "examples", patch],
            cwd=root)
        subprocess.run(["tar", "-xf", "-"], input=files, cwd=source, check=True)
        if (source/patch).read_bytes() != (root/patch).read_bytes():
            raise ValueError("F15 patch changed")
        subprocess.run(["git", "apply", "--whitespace=error-all", patch], cwd=source, check=True)
        options = ["--features", "llvm-orc"] if orc else []
        subprocess.run(["cargo", "build", "--locked", "--release", "--bin", "xdl",
                        "--target-dir", output, *options], cwd=source, check=True)
    return output/"release/xdl"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orc", action="store_true")
    print(build(parser.parse_args().orc))
