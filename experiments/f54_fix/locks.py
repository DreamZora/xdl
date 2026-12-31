"""Check dependency ownership, explicit upgrade and rollback using the old and new coding roots."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xumi_tools.project import build, digest, encoded
from ..stage76.recovery import edit
from ..stage80direct.catalog import LIBS, project
from ..stage80direct.projects.locks import PRIVATE, refuse
from . import require, sources


def check(compiler, old, fixed, key):
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        work, cache = base / "duo", base / "cache"
        manifest = project(work, key)
        lib, lock = work / "stdlib", work / "xdl.lock"

        def run(create):
            first = build(manifest, compiler, cache=cache, write_lock=create, locked=not create)
            hot = build(manifest, compiler, cache=cache, locked=True)
            cold = build(manifest, compiler, locked=True)
            require(first.artifacts == hot.artifacts == cold.artifacts, "different cached build")
            trace = first.report["units"]["@root"]["traces"]["suite"]
            require(trace["checked"] == trace["samples"] == 256 and
                    hot.report["units"]["@root"]["state"] == "reused", "unexpected replay")
            return dict(lock=digest(lock), outputs=first.report["units"]["@root"]["sha256"], trace=trace)

        shutil.copytree(old, lib)
        original = run(True)
        prior = lock.read_bytes()
        lib.rename(base / "original")
        shutil.copytree(fixed, lib)
        # Keys are compared in lexical order. The native catalog precedes std/XIndexValid.xdl.
        change = (["imports", "stdlib/native/coding.xdl", "sha256"] if key == "native"
                  else ["imports", PRIVATE])
        bad = {"upgrade": refuse(manifest, compiler, cache, change)}
        current = run(True)
        binding = json.loads(lock.read_bytes())["imports"][PRIVATE]
        require(binding == dict(key=key + ".coding", public=False, library="Coding", kind="module",
                                name="XIndexValid", sha256=digest(work / PRIVATE)), "wrong owner")
        require(current["trace"] == original["trace"] and current["lock"] != original["lock"] and
                current["outputs"]["signature"] == original["outputs"]["signature"] and
                current["outputs"]["ir"] != original["outputs"]["ir"], "wrong upgrade")
        with edit(work / PRIVATE, (work / PRIVATE).read_bytes() + b"\n"):
            bad["private"] = refuse(manifest, compiler, cache, ["imports", PRIVATE, "sha256"])
        require(run(False) == current, "private dependency recovery")
        lib.rename(base / "fixed")
        (base / "original").rename(lib)
        bad["downgrade"] = refuse(manifest, compiler, cache, change)
        lock.write_bytes(prior)
        require(run(False) == original, "rollback")
        return dict(official=original, trial=current, stale=bad)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "baseline", "root", "out"):
        cli.add_argument("--" + key, type=Path, required=True)
    args = cli.parse_args()
    exe = args.compiler.resolve(strict=True)
    report = dict(compiler=digest(exe), source=sources(args.root),
                  keys={key: check(exe, args.baseline, args.root, key) for key in LIBS})
    with args.out.open("xb") as stream:
        stream.write(encoded(report))
