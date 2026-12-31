"""Exercise two historical kits, one unpacked RC2 and its matching ORC build."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from xumi_tools.coverage import require
from xumi_tools.project import encoded
from ..stage78.__main__ import run as cross
from . import identify_all, library, migration


def run(preview, old, candidate, revision, out):
    compiler = candidate / "dist/kit/xdl"
    orc = candidate / "jit/release/xdl"
    programs = dict(baseline=old, compiler=compiler, orc=orc)
    identity = identify_all(preview, old, compiler, orc, revision)
    require(not any(out.is_relative_to(root) for root in (preview.parent, old.parent, candidate)),
            "use an output directory outside the installations")
    out.mkdir(parents=True)
    results = dict(identity=identity)

    def record(name, data):
        results[name] = data
        (out / (name + ".json")).write_bytes(encoded(data))
        print("verified", name, flush=True)

    record("editor", migration.editor(old, compiler, revision, out / "lsp"))
    with ThreadPoolExecutor(1) as worker:
        suites = worker.submit(library.full, programs, out / "stdlib", 2)
        record("migration", migration.chain(preview, old, compiler, identity, out / "upgrades"))
        record("mask", migration.mask_upgrade(old, compiler, out / "locks"))
        record("points", library.exhaustive(programs, out / "arithmetic"))
        record("cross", cross(compiler, old, compiler.parent / "stdlib", out / "cross"))
        record("numeric", library.numeric(programs, out / "width"))
        record("library", suites.result())
    require(identity == identify_all(preview, old, compiler, orc, revision), "installation changed")
    (out / "results.json").write_bytes(encoded(results))
    print("Two upgrades, library contracts and cross-feature checks passed for", identity["package"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("preview", "rc1", "candidate", "out"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--revision", required=True, help="full RC2 commit")
    args = parser.parse_args()
    run(args.preview.resolve(strict=True), args.rc1.resolve(strict=True), args.candidate.resolve(strict=True),
        args.revision, args.out.resolve())
