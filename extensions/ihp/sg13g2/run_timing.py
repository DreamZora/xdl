"""Run the explicitly selected timing adapter in this package."""
from pathlib import Path

from engine.timing.__main__ import main

if __name__ == "__main__":
    raise SystemExit(main(package=Path(__file__).resolve().parent))
