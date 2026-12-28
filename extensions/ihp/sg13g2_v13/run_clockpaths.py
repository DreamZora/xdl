"""Run the explicitly selected clockpaths adapter in this package."""
from pathlib import Path

from engine.clockpaths.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main(package=Path(__file__).resolve().parent))
