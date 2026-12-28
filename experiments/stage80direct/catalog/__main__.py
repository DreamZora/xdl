"""Verify the two catalog paths, private membership, wrong locks and recovery."""
import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xdl_tools.coverage import require
from xdl_tools.project import build, digest, encoded
from ...stage76.recovery import edit
from ...stage78lang.replay import call
from ...stage86edits import RC2
from .. import prepare, prepare_snapshot
from ..projects.locks import PRIVATE, refuse
from . import HERE, LIBS, project


def check(base, compiler, key, current, previous):
    root, cache = base / key, base / (key+"-cache")
    manifest = project(root, key)
    lib = root/"stdlib"
    lock = root/"xdl.lock"
    top = root/"Duo.xdl"
    source = top.read_text()
    prefix = key+"$coding$$"

    def run(new):
        first = build(manifest, compiler, cache=cache, write_lock=new, locked=not new)
        hot = build(manifest, compiler, cache=cache, locked=True)
        cold = build(manifest, compiler, locked=True)
        require(first.artifacts == cold.artifacts == hot.artifacts, "mismatched artifacts")
        for result, state in ((hot, "reused"), (cold, "rebuilt"),
                              (first, "rebuilt" if new else "reused")):
            unit = result.report["units"]["@root"]
            require(unit["state"] == state and unit["traces"]["suite"]["checked"] == 256, "wrong replay")
        units = cold.artifacts["ir"]["definitions"]
        sub = prefix+"XIndexValid$N$3"
        for pick in ("a", "b"):
            child = units["Duo"]["instances"][pick]["definition"]
            require(units[child]["instances"]["check"]["definition"] == sub, "unbound check")
        private = json.loads(lock.read_bytes())["imports"][PRIVATE]
        require(private == dict(name="XIndexValid", public=False, kind="module", key=key+".coding",
                                library="Coding", sha256=digest(root/PRIVATE)), "private lock mismatch")
        return dict(lock=digest(lock), private=private, trace=unit["traces"]["suite"], units=sorted(units))

    def cli(text, fails):
        with edit(top, text.encode()):
            return call(root, compiler, top.name, "--library-root", "stdlib", "--emit", "ir", fails=fails)

    shutil.copytree(previous, lib)
    prior = cli(source, key == "native")
    if key == "native":
        require("E_MODULE" in prior and prefix+"XIndexValid" in prior, "missed missing dependency")
    lib.rename(base/(key+"-old"))
    shutil.copytree(current, lib)
    if key == "std":
        require(prior == cli(source, False), "std changed")
    result = run(True)
    alt = "native" if key == "std" else "std"
    both = cli(f"import {alt}.coding as Alt\n"+source.replace("C.XMux", "Alt.XMux"), True)
    require("E_LIBRARY" in both and "already belongs to library" in both, "cross-owner source accepted")
    with edit(root/PRIVATE, (root/PRIVATE).read_bytes()+b"\n"):
        result["stale"] = refuse(manifest, compiler, cache, ["imports", PRIVATE, "sha256"])
    require(run(False) == {k: v for k, v in result.items() if k != "stale"}, "failed rollback")
    result.update(conflict=both, prior=prior if key == "native" else "same IR")
    return result


def collect(exe):
    require(digest(exe) == RC2, "need RC2")
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        current, previous = base/"fresh", base/"prior"
        old = prepare_snapshot(HERE.parents[2]/"stdlib", previous)
        new = prepare(HERE.parents[2]/"stdlib", current)
        require(old.keys() == new.keys() and [k for k in new if new[k] != old[k]] == ["native/coding.xdl"],
                "unexpected component change")
        result = {key: check(base, exe, key, current, previous) for key in LIBS}
        require(result["std"]["trace"] == result["native"]["trace"], "different behavior")
        return dict(compiler=RC2, source=digest(HERE/"Duo.xdl"), results=result,
                    before=old["native/coding.xdl"], after=new["native/coding.xdl"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = collect(args.compiler.resolve(strict=True))
    with args.out.open("xb") as stream:
        stream.write(encoded(data))
