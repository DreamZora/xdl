"""Exercise RC1 and RC2 dependency locks in isolated, relocatable copies."""
import argparse
from itertools import product
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import ProjectError, build, digest, encoded
from ...evidence import read_json
from ...holdout import RECORDED
from ...stage76 import fingerprint, inventory, lines
from ...stage76.__main__ import identify
from ...stage76.recovery import edit
from ...stage78lang.replay import call
from ...stage80select.checked import source
from . import (BROKEN, CASES, DUAL, HERE, LEGACY, LIBRARY, PRIVATE, SELECT, component,
               expected, lock_value, vectors, verify_graph)


def configure(case, work, dual):
    name = "Cold"+case.name
    top = name+".xdl"
    (work/top).write_text(source(SELECT/top, dual))
    roots = ["extra", "stdlib"] if dual else ["stdlib"]
    if dual:
        shutil.copytree(LIBRARY/"checked", work/"extra/checked")
        shutil.copyfile(DUAL, work/PRIVATE)
    params = "".join(f"{k} = {v}\n" for k, v in case.params.items())
    (work/"xdl.toml").write_text(f'version = 1\ntop = "{name}"\nsource = "{top}"\n'
                                 f'library_roots = {json.dumps(roots)}\n[params]\n{params}'
                                 '[tests]\nlegal = "legal.jsonl"\n')
    # Leave this test unchanged even in the broken version. Detect the fault independently below.
    pin = next(iter(case.outputs))
    (work/"legal.jsonl").write_text(lines(
        dict(inputs=pins, expect={pin: int(bits[:-1], 2), "valid": 1})
        for pins, bits in vectors(case) if not pins["mask"] and bits[-1] == "1"))
    (work/"all.jsonl").write_text(lines(dict(inputs=pins) for pins, _ in vectors(case)))


def trial(case, work, exe, cache, mode, *, create=False):
    manifest, lock = work/"xdl.toml", work/"xdl.lock"
    before = inventory(work)
    first = build(manifest, exe, cache=cache, events=True, locked=not create, write_lock=create)
    hot = build(manifest, exe, cache=cache, events=True, locked=True)
    clean = build(manifest, exe, events=True, locked=True)
    units = [run.report["units"]["@root"] for run in (first, hot, clean)]
    for run, unit in zip((first, hot, clean), units, strict=True):
        require(run.report["compiler_sha256"] == digest(exe) and run.artifacts == clean.artifacts
                and (unit | dict(state="rebuilt")) == units[-1], "inconsistent project builds")
    require(units[1]["state"] == "reused" and units[-1]["state"] == "rebuilt", case.key)
    legal = units[-1]["traces"]["legal"]
    require(legal["events"] == legal["checked"] == case.n and legal["engine"] == "interpreter", legal)
    dual = mode != "std"
    bindings = lock_value(work, dual)
    require(lock.read_bytes() == encoded(bindings), "unexpected lock")
    top = "Cold"+case.name+".xdl"
    cmd = [exe, top]
    for root in bindings["library_roots"]:
        cmd += ["--library-root", root]
    for key, value in case.params.items():
        cmd += ["-P", f"{key}={value}"]
    graph = json.loads(call(work, *cmd, "--emit", "ir"))
    require(graph == clean.artifacts["ir"], "direct invocation used different dependencies")
    verify_graph(case, graph, dual)
    trace = [json.loads(line) for line in call(work, *cmd, "--events", "all.jsonl", "--known-bits").splitlines()]
    status = trace.pop()
    require(status == dict(status="ok", engine="interpreter", events=len(trace), checked=0)
            and trace == list(expected(case, mode)), (case.key, mode, trace))
    after = inventory(work)
    require(after == (before | {"xdl.lock": digest(lock)} if create else before), "changed project")
    return units[0]["state"], dict(lock=digest(lock), top=digest(work/top), inputs=digest(work/"all.jsonl"),
                                    key=units[0]["key"], artifacts=units[0]["sha256"], legal=legal["sha256"],
                                    events=len(trace), trace=fingerprint(trace),
                                    valid="".join(str(p["value"]) if p["known"] else "x"
                                                  for p in (r["after"]["valid"] for r in trace)))


def refuse(work, exe, cache, changed):
    previous, saved = inventory(work), inventory(cache)
    modes = {}
    for locked, directory in product((False, True), (cache, None)):
        key = ("locked" if locked else "default")+("-hot" if directory else "-cold")
        try:
            build(work/"xdl.toml", exe, cache=directory, events=True, locked=locked)
        except ProjectError as error:
            require(error.code == "E_LOCK" and error.context["changed"] == changed
                    and error.context["actual"] == previous["xdl.lock"], str(error))
            modes[key] = error.code
        else:
            raise ValueError(f"stale lock accepted: {changed} {key}")
        require(inventory(work) == previous and inventory(cache) == saved, f"mutation after {key}")
    return dict(changed=changed, modes=modes)


def challenge(case, work, exe, cache, good):
    active = component(case)
    unused = "XOneHotDecode" if case.w else "XMux"
    changes = {"declaration": "extra/checked/select.xdl", "active": f"extra/checked/{active}.xdl",
               "unused": f"extra/checked/{unused}.xdl", "transitive": f"stdlib/std/{active}.xdl"}
    failures = {}
    for label, path in changes.items():
        with edit(work/path, (work/path).read_bytes()+b"\n"):
            failures[label] = refuse(work, exe, cache, ["imports", path, "sha256"])
    private, lock = work/PRIVATE, work/"xdl.lock"
    changed = ["imports", PRIVATE, "sha256"]
    with edit(private, LEGACY.read_bytes()):
        failures["equivalent"] = refuse(work, exe, cache, changed)
    with edit(private, BROKEN), edit(lock, lock.read_bytes()):
        failures["broken"] = refuse(work, exe, cache, changed)
        state, wrong = trial(case, work, exe, cache, "broken", create=True)
        require(state == "rebuilt" and wrong["valid"][4] == "1" and good["valid"][4] == "0"
                and wrong["artifacts"]["signature"] == good["artifacts"]["signature"]
                and wrong["legal"] == good["legal"] and wrong["trace"] != good["trace"]
                and wrong["lock"] != good["lock"], "missing invalid-index witness")
        with edit(private, DUAL.read_bytes()):
            failures["reverse"] = refuse(work, exe, cache, changed)
    require(trial(case, work, exe, cache, "dual") == ("reused", good), "failed valid restore")
    return failures, wrong


def exercise(case, old, new, folder):
    baseline, work, fresh, cache = [folder/path for path in ("original", "升级 A", "fresh", "cache")]
    shutil.copytree(old.parent/"stdlib", baseline/"stdlib")
    configure(case, baseline, False)
    states, errors = {}, {}
    states["rc1"], old_result = trial(case, baseline, old, cache, "std", create=True)
    frozen = inventory(baseline)
    shutil.copytree(baseline, work)

    def check(phase, directory, exe, mode, reference, create=False):
        states[phase], row = trial(case, directory, exe, cache, mode, create=create)
        require(row == reference, f"{case.key} {phase} changed")

    states["compiler"], rc2 = trial(case, work, new, cache, "std")
    require(old_result["key"] != rc2["key"] and (old_result | {"key": rc2["key"]}) == rc2,
            "unexpected compiler-only change")
    shutil.copytree(new.parent/"stdlib", work/"stdlib", dirs_exist_ok=True)
    require(inventory(work/"stdlib") == inventory(new.parent/"stdlib"), "RC2 stdlib")
    check("stdlib", work, new, "std", rc2)
    configure(case, work, True)
    errors["upgrade"] = refuse(work, new, cache, ["imports", PRIVATE])
    states["migrate"], dual = trial(case, work, new, cache, "dual", create=True)
    require(rc2["inputs"] == dual["inputs"] and rc2["legal"] == dual["legal"]
            and rc2["trace"] != dual["trace"], "missing valid distinction")
    shutil.copytree(new.parent/"stdlib", fresh/"stdlib")
    configure(case, fresh, True)
    check("fresh", fresh, new, "dual", dual, create=True)
    result = dict(rc1=old_result, rc2_key=rc2["key"], dual=dual, states=states, refusals=errors)
    if case.n == 3:
        failures, result["broken"] = challenge(case, work, new, cache, dual)
        errors.update(failures)

    configure(case, work, False)
    errors["downgrade"] = refuse(work, new, cache, ["imports", PRIVATE])
    shutil.copyfile(baseline/"xdl.lock", work/"xdl.lock")
    check("revert", work, new, "std", rc2)
    shutil.copytree(old.parent/"stdlib", work/"stdlib", dirs_exist_ok=True)
    check("rc1_again", work, old, "std", old_result)
    require(states == dict(rc1="rebuilt", compiler="rebuilt", stdlib="reused", migrate="rebuilt",
                           fresh="reused", revert="reused", rc1_again="reused"), states)
    require(inventory(baseline) == frozen == {k: v for k, v in inventory(work).items()
                                               if not k.startswith("extra/")}, "rollback changed original")
    return result, (baseline/"xdl.lock").read_bytes(), (fresh/"xdl.lock").read_bytes()


def run(old, new, out):
    kits = read_json(RECORDED, "experiments/stage83mig/results.json")["identity"]["kits"]

    def check_kits():
        for label, exe in (("rc1", old), ("rc2", new)):
            kit = kits[label]
            require(not out.is_relative_to(exe.parent) and digest(exe) == kit["compiler"]
                    and identify(exe, kit["version"].split()[1], False) == kit, label)

    check_kits()
    out.mkdir(parents=True)
    report = dict(kits={name: kits[name] for name in ("rc1", "rc2")}, cases={})
    for case in CASES:
        with TemporaryDirectory() as tmp:
            row, rc1, dual = exercise(case, old, new, Path(tmp))
        report["cases"][case.key] = row
        for label, data in (("rc1", rc1), ("dual", dual)):
            path = out/(label+"-lock.json")
            if not path.exists():
                path.write_bytes(data)
            require(path.read_bytes() == data, "dependency lock depends on caller or parameters")
    check_kits()
    (out/"results.json").write_bytes(encoded(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("old", "compiler", "out"):
        parser.add_argument("--"+option, type=Path, required=True)
    args = parser.parse_args()
    run(args.old.resolve(strict=True), args.compiler.resolve(strict=True), args.out.resolve())
