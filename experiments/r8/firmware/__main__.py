"""Rebuild the linked program and exercise the software model."""
import json
from tempfile import TemporaryDirectory

from . import build
from .check import execute


def main():
    with TemporaryDirectory(prefix="xumi-r8-fw-") as tmp:
        rom = build(tmp)
    for scenario in ("", "gpio", "copy", "tail", "guard", "irq"):
        print(scenario or "success", json.dumps(execute(rom, fault=scenario), sort_keys=True))


if __name__ == "__main__":
    main()
