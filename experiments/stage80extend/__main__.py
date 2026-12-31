"""Recheck XExtend with the installed RC1 kit, development xdl and explicit ORC."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.project import build
from ..stage80narrow.locks import FILES, install, stale
from . import CASES, HERE, ROOT, SOURCE, apps, call, digest, fingerprint, require, unit, window

OLD = "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a"
NEW = "f80900b27a85405414ee22946a18decbda7a644a520cfee40e2d9e0486516096"


def upgrade(tmp, old, compiler):
    key = str(SOURCE.relative_to(ROOT))
    baseline = {name: digest(old.parent/name) for name in FILES}
    require(baseline == {name: digest(ROOT/name) for name in FILES}, "different numeric package")
    top = "PulseWindow.xdl"
    result = dict(sources=baseline, states={}, failures={})
    for phase, exe, state in [("old", old, "rebuilt"), ("move", compiler, "rebuilt"),
                               ("rollback", old, "reused")]:
        work = tmp/phase
        work.mkdir()
        install(work, ROOT if phase == "move" else old.parent)
        (work/top).write_bytes((HERE/"grouped"/top).read_bytes())
        manifest = work/"xdl.toml"
        manifest.write_text('version = 1\ntop = "PulseWindow"\nsource = "PulseWindow.xdl"\nlibrary_roots = ["stdlib"]\n')
        lock = work/"xdl.lock"
        if phase == "old":
            build(manifest, exe, write_lock=True)
            saved = lock.read_bytes()
            require(set(json.loads(saved)["imports"]) == set(FILES), "lock coverage")
            result["rc1_lock"] = json.loads(saved)
        else:
            lock.write_bytes(saved)

        def check(expected):
            actual = build(manifest, exe, cache=tmp/"cache", locked=True)
            clean = build(manifest, exe, locked=True)
            require(actual.artifacts == clean.artifacts and lock.read_bytes() == saved, "stale outputs")
            require(actual.report["units"]["@root"]["state"] == expected, "wrong cache state")
            require(actual.report["compiler_sha256"] == digest(exe), "wrong compiler")
            return actual.artifacts

        result["states"][phase] = state
        artifacts = check(state)
        if phase == "old":
            result["artifacts"] = fingerprint(artifacts)
        require(result["artifacts"] == fingerprint(artifacts), "RC1 output drift")
        if phase == "move":
            wrong = SOURCE.read_bytes().replace(b"cat(fill,", b"cat(zeros,")
            require(wrong != SOURCE.read_bytes(), "missing fault")
            result["failures"][key] = stale(work, exe, tmp/"cache", key, wrong)
            require(check("reused") == artifacts, "failed restore")
            wrong_root = work/key
            signature = call(work, exe, key, "--emit", "signature")
            wrong_root.write_bytes(wrong)
            require(call(work, exe, key, "--emit", "signature") ==
                    signature,
                    "fault changed signature")
            build(manifest, exe, write_lock=True)
            changed = build(manifest, exe, locked=True, cache=tmp/"cache")
            require(lock.read_bytes() != saved and changed.artifacts != artifacts
                    and changed.report["units"]["@root"]["state"] == "rebuilt", "stale dependency")
            result["changed"] = fingerprint(changed.artifacts)
            sample = work/"check.jsonl"
            sample.write_text(json.dumps(dict(inputs=dict(descriptor=32769, trigger_tick=0)))+"\n")
            def offset():
                out = call(work, exe, top, "--library-root", "stdlib", "--sim", sample)
                return json.loads(out.splitlines()[0])["after"]["offset_ticks"]
            result["wrong_offset"] = offset()
            require(result["wrong_offset"] == 128, "negative offset mutation")
            result["failures"]["reverse"] = stale(work, exe, tmp/"cache", key, SOURCE.read_bytes())
            wrong_root.write_bytes(SOURCE.read_bytes())
            lock.write_bytes(saved)
            require(check("reused") == artifacts, "restore after relock")
            result["restored_offset"] = offset()
            require(result["restored_offset"] == 1920, "negative offset restoration")

    for case, args, code in [
        ("W0", [SOURCE, "-P", "W=0"], "E_PARAM"), ("E0", [SOURCE, "-P", "E=0"], "E_PARAM"),
        ("too_wide", [SOURCE, "-P", "W=8", "-P", "E=9"], "E_CONSTRAINT"),
        ("unbound", [HERE/"grouped"/top], "E_IMPORT")
    ]:
        require(code in call(work, compiler, *args, "--emit", "signature", fails=True), case)
        result["failures"][case] = code
    return result


def run(c, b, o):
    """Run the same vectors on an independently identified compiler pair."""
    result = dict(compiler=digest(c), baseline=digest(b), orc=digest(o))
    with TemporaryDirectory() as d:
        result["upgrade"] = upgrade(Path(d), b, c)

    def isolated(pair):
        with TemporaryDirectory() as tmp:
            if isinstance(pair, tuple):
                return unit(Path(tmp), c, b, o, *pair)
            return window(Path(tmp), c, o, pair)

    with ThreadPoolExecutor(3) as pool:
        keys = [f"{w}+{e}" for w, e in CASES] + ["initial", "edited"]
        result["checks"] = dict(zip(keys, pool.map(isolated, [*CASES, False, True]), strict=True))
    result["projects"] = apps.run(c, o)
    require(digest(c) == result["compiler"] and digest(b) == result["baseline"]
            and digest(o) == result["orc"], "compiler changed")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("compiler", "baseline", "orc"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    c, b, o = (p.resolve(strict=True) for p in (args.compiler, args.baseline, args.orc))
    require(digest(c) == NEW and digest(b) == OLD, "wrong compiler pair")
    print(json.dumps(run(c, b, o), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
