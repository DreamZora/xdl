"""Explicitly selected two-clock project check."""
from pathlib import Path

from engine.dual.driver import main

if __name__ == "__main__":
    raise SystemExit(main(Path(__file__).resolve().parent))
