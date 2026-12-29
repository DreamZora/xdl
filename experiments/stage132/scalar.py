"""Cross the stage 131 scalar-argument and stage 132 memory contracts."""
import argparse
import json
from pathlib import Path

from .__main__ import HERE, exercise, synchronous


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    actual = exercise(parser.parse_args().compiler.resolve(strict=True), synchronous("bitstore"))
    direct = json.loads((HERE/"results.json").read_text())["runs"]["flags-1-2"]
    if actual != direct:
        raise ValueError(("scalar argument versus direct bit RAM", actual, direct))
    print(f"bitstore: {actual['events']} events, four formats match direct bit RAM")
