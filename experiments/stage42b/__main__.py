"""Export a checked project and the physical evidence for exactly one configuration."""
import argparse
import json
from pathlib import Path
import subprocess

from xumi_tools.project import ProjectError

from . import Choice, DEPTHS, EVIDENCE, IMAGES, TARGETS, VARIANTS, config
from .project import Catalog, check, select


DEFAULTS = dict(default=Path("target/release/xumi"), forward=Path("target/forward/release/xumi"),
                word=Path("target/word/release/xumi"))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--target", choices=TARGETS, required=True)
    cli.add_argument("--variant", choices=VARIANTS, required=True)
    cli.add_argument("--depth", choices=DEPTHS, type=int, required=True)
    cli.add_argument("--image", choices=IMAGES, default="original")
    cli.add_argument("--compiler", type=Path)
    cli.add_argument("--evidence", type=Path, default=EVIDENCE)
    cli.add_argument("--cache", type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="new directory")
    mode.add_argument("--check", type=Path, help="compare an existing selection with a clean rebuild")
    args = cli.parse_args()
    if args.cache and args.check:
        cli.error("--check always rebuilds without --cache")
    choice = Choice(args.depth, args.variant, args.image, args.target)
    compiler = args.compiler or DEFAULTS[config(choice.variant)[0]]
    try:
        catalog = Catalog(args.evidence)
        if args.check:
            summary, state = check(catalog, choice, compiler, args.check)
        else:
            summary, state = select(catalog, choice, compiler, args.out, args.cache)
    except (OSError, ValueError, ProjectError, KeyError, TypeError, subprocess.SubprocessError) as error:
        cli.error(str(error))
    print(json.dumps(dict(cache=state, **summary), sort_keys=True))
    # A useful, reproducible failure report must not turn into a passing build.
    return int(summary["device"]["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
