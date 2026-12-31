"""Exercise real project locks without changing the std.coding import."""
from itertools import product
import json
from pathlib import Path
import shutil

from xumi_tools.coverage import require
from xumi_tools.project import ProjectError, build, digest, encoded
from ....stage6a.oracle import vectors_text
from ....stage7a.runner import check_hierarchy
from ....stage76 import inventory
from ....stage76.recovery import edit
from ....stage80second import CORDIC_SHIFT, hierarchy, source

from .. import graph, second_input

from experiments.holdout import original

HERE = original(Path(__file__).resolve().parents[2]) / "projects/locks"
PRIVATE = "stdlib/std/XIndexValid.xdl"


def expected_lock(library):
    lock = json.loads(second_input("locks/rc1-lock.json"))
    files = lock["imports"]
    files[PRIVATE] = dict(key="std.coding", kind="module", library="Coding",
                          name="XIndexValid", public=False)
    for path in (PRIVATE, "stdlib/std/coding.xdl", "stdlib/std/XMux.xdl", "stdlib/std/XOneHotDecode.xdl"):
        files[path]["sha256"] = digest(library/path.removeprefix("stdlib/"))
    lock["libraries"]["std.coding"]["sha256"] = files["stdlib/std/coding.xdl"]["sha256"]
    return encoded(lock)


def project(work, case, arm):
    top = case.name
    (work/(top+".xdl")).write_text(source(top, arm))
    (work/"vectors.jsonl").write_text(vectors_text(case))
    libs = []
    if top == "Cordic":
        shutil.copyfile(CORDIC_SHIFT, work/CORDIC_SHIFT.name)
        libs.append(CORDIC_SHIFT.name)
    (work/"xdl.toml").write_text(f'version=1\ntop="{top}"\nsource="{top}.xdl"\nlibs={json.dumps(libs)}\n'
                                 'library_roots=["stdlib"]\n[tests]\nsuite="vectors.jsonl"\n')
    return inventory(work)


def refuse(manifest, exe, cache, field):
    work = manifest.parent
    saved = inventory(work), inventory(cache)
    modes = {}
    for locked, folder in product((False, True), (cache, None)):
        try:
            build(manifest, exe, locked=locked, cache=folder)
        except ProjectError as err:
            require(err.code == "E_LOCK" and err.context["changed"] == field, str(err))
            label = ("locked" if locked else "default")+("-hot" if folder else "-cold")
            modes[label] = err.code
        else:
            raise ValueError("wrong lock allowed")
        require(saved == (inventory(work), inventory(cache)), "refusal mutated project")
    return dict(changed=field, modes=modes)


def exercise(work, exe, case, arm, direct):
    cache = work.parent/"cache"
    manifest, lock = work/"xdl.toml", work/"xdl.lock"
    files = project(work, case, arm)
    old = second_input("locks/rc1-lock.json")
    new = expected_lock(direct)
    errors = {}

    def trial(candidate, create):
        state = "rebuilt" if create else "reused"
        first = build(manifest, exe, locked=not create, write_lock=create, cache=cache)
        hot = build(manifest, exe, locked=True, cache=cache)
        clean = build(manifest, exe, locked=True)
        report = clean.report["units"]["@root"]
        for run, wanted in ((first, state), (hot, "reused"), (clean, "rebuilt")):
            require(run.report["compiler_sha256"] == digest(exe) and run.artifacts == clean.artifacts
                    and run.report["units"]["@root"] == (report | dict(state=wanted)), "build drift")
        trace = report["traces"]["suite"]
        require(trace["engine"] == "interpreter" and trace["samples"] == trace["checked"] == len(case.vectors),
                "incorrect simulation")
        require(lock.read_bytes() == (new if candidate else old), "unexpected dependency lock")
        require(all(digest(work/k) == v for k, v in files.items()), "project changes")
        units = clean.artifacts["ir"]["definitions"]
        check_hierarchy(units, (graph if candidate else hierarchy)(case.name, arm))
        for unit in units.values():
            path = unit["module"].replace("std$coding$$", "stdlib/std/")+".xdl"
            require(unit["source"] == path, path)
        return dict(key=report["key"], artifacts=report["sha256"], trace=trace, lock=digest(lock))

    shutil.copytree(exe.parent/"stdlib", work/"stdlib")
    original = trial(False, True)
    saved = inventory(work)
    (work/"stdlib").rename(work.parent/"prior")
    shutil.copytree(direct, work/"stdlib")
    errors["upgrade"] = refuse(manifest, exe, cache, ["imports", PRIVATE])
    current = trial(True, True)
    require(original["key"] != current["key"] and original["trace"] == current["trace"]
            and original["artifacts"]["signature"] == current["artifacts"]["signature"]
            and original["artifacts"]["ir"] != current["artifacts"]["ir"], "migration drift")
    private = work/PRIVATE
    bad = private.read_bytes().replace(b"drive valid = !exceeds[K - 1]", b"drive valid = 0")
    with edit(private, bad):
        errors["private"] = refuse(manifest, exe, cache, ["imports", PRIVATE, "sha256"])
    require(trial(True, False) == current, "failed private restore")
    (work/"stdlib").rename(work.parent/"candidate")
    (work.parent/"prior").rename(work/"stdlib")
    errors["downgrade"] = refuse(manifest, exe, cache, ["imports", PRIVATE])
    lock.write_bytes(old)
    require(trial(False, False) == original and inventory(work) == saved, "rollback drift")
    return dict(files=files, rc2=original, direct=current, refusals=errors)
