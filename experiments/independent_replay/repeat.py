"""Two additional fixed blocks after the independent-file and control blocks."""
from argparse import ArgumentParser
from pathlib import Path

from ..patch_release import require
from .__main__ import run

if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    for key in ("root", "base", "release", "jit"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    for name in ("release", "control"):
        require((args.root / name / "manifest.json").is_file(), "missing first measurement")
    for name in ("second", "third"):
        run(args.root / name, args.base.resolve(), args.release.resolve(), args.jit.resolve(), False)
