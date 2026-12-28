"""Select HX1K single-block memory mapping or the explicit logic control."""
from pathlib import Path
import sys

from xdl_tools.mapping.__main__ import main as mapping


def main():
    # The extension owns the target and fixes the requested hardware class.
    # Keep all source, image, validation and publication rules in mapping.
    args = sys.argv[1:]
    for arg in args:
        key = arg.partition("=")[0]
        if key.startswith("--") and any(k.startswith(key) for k in ("--target", "--require")):
            print("E_PROFILE ice40.ram:map owns --target and --require ram", file=sys.stderr)
            return 2
    request = [] if "--logic" in args else ["--require", "ram"]
    previous = sys.argv
    try:
        sys.argv = [previous[0], *args, "--target", str(Path(__file__).with_name("hx1k.toml")), *request]
        return mapping()
    finally:
        sys.argv = previous


if __name__ == "__main__":
    raise SystemExit(main())
