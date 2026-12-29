"""Replay an unsaved multi-file edit and the sealed garage reviews."""
from argparse import ArgumentParser
import json
from pathlib import Path

from .checks import saved_vs_overlays
from .editor import survey
from .judging import garage_results


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("compiler", type=Path)
    exe = parser.parse_args().compiler.resolve(strict=True)
    rain = saved_vs_overlays(exe)
    print(json.dumps(dict(editor=survey(exe, rain["history"]), rain=rain,
                          garage=garage_results(exe)), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
