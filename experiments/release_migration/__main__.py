"""Run the RC2 to stable migration or verify the saved, path-free evidence."""
import argparse
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from ..stage83build import read
from ..stage83mig.library import exhaustive
from . import BUILD, HERE, review
from .protocol import editor, installations, locks, migrate


def run(old, new, build, work):
    require(all(not work.is_relative_to(root) for root in (old, new)), "output inside installation")
    compilers = dict(old=old / "dist/kit/xdl", new=new / "dist/kit/xdl")
    programs = dict(baseline=compilers["old"], compiler=compilers["new"], orc=new / "jit/release/xdl")
    identity, kits = installations(old, new, programs, build)
    work.mkdir(parents=True)
    result = dict(identity=identity,
                  migration=migrate(kits, compilers, work / "protocol"),
                  locks=locks(compilers, work / "mask"),
                  editor=editor(kits, compilers, work / "editor"),
                  points=exhaustive(programs, work / "arithmetic"))
    require(installations(old, new, programs, build) == (identity, kits), "changed installation")
    review(result, build)
    (work / "results.json").write_bytes(encoded(result))
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--build", type=Path, default=BUILD)
    for key in ("old", "new", "work"):
        cli.add_argument("--" + key, type=Path)
    args = cli.parse_args()
    build = read(args.build)
    if args.old and args.new and args.work:
        result = run(args.old.resolve(strict=True), args.new.resolve(strict=True), build, args.work.resolve())
    elif args.old or args.new or args.work:
        cli.error("supply --old, --new, --work together")
    else:
        result = read(HERE / "results.json")
    print(encoded(review(result, build)).decode(), end="")
