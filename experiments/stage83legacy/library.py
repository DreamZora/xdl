"""Verify unpacked historical programs and the package that supplied each one."""
import argparse
from pathlib import Path

from ..stage72 import encode, require
from ..stage77.__main__ import package
from . import RC1, read


def history(preview, rc1):
    verified = read(RC1)
    kits = dict(preview=package(preview), rc1=package(rc1))
    require(kits == dict(preview=verified["baseline"], rc1=verified["package"]), "historical identity")
    return kits


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("preview", "rc1"):
        parser.add_argument(key, type=Path)
    args = parser.parse_args()
    print(encode(history(args.preview, args.rc1)).decode(), end="")
