"""RC2 => stable => RC2, with a separate new project and a backup binary."""
import json
import os
import shutil
import subprocess
import sys

from xumi_tools.coverage import require
from xumi_tools.project import build, digest, encoded
from ..stage76 import ARGS, PHASES, Trial, fingerprint, inventory
from ..stage76.__main__ import compare, identify, trial
from ..stage76.audit import audit
from ..stage76.protocol import FORMATS, replay
from ..stage77.__main__ import package
from ..stage83build import MASK, read
from ..stage83mig.library import legacy_slot
from ..stage83mig.migration import stale
from . import BASE, CASES, HERE, RC, TOOLS, editor_source, git


def installations(old, new, programs, receipt):
    before, after = package(old), package(new)
    require(before["sha256"] == RC["identity"]["package"] and after == receipt["package"]
            and after["version"] == "1.0.0" and after["channel"] == "stable", "wrong distribution")
    original, current = programs["baseline"], programs["compiler"]
    prior = identify(original, "1.0.0-rc.2", False)
    require(prior == BASE, "wrong RC2 kit")
    # The stage76 channel table predates stable. Keep its ELF checks and bind
    # to the actual stable channel, files and release.json checked by package().
    kit = identify(current, "1.0.0", True)
    release = current.parent / "release.json"
    require(kit["version"] == "xdl 1.0.0" and kit["compiler"] == after["compiler"]
            and inventory(current.parent) == read(release)["sha256"] | {"release.json": digest(release)},
            "installation differs from stable archive")
    kit.update(commit=after["commit"], release=digest(release), trial=after["trial"])
    for name in ("stdlib", "examples"):
        require(inventory(original.parent / name) == inventory(current.parent / name), f"changed {name}")
    binaries = read(new / "f45.json")["binaries"]
    require(binaries == receipt["programs"] and digest(programs["orc"]) == binaries["orc"]
            and subprocess.check_output([programs["orc"], "--version"], text=True).strip() == kit["version"],
            "incorrect ORC build")
    identity = dict(rc2=before["sha256"], stable=after["sha256"], programs=binaries,
                    examples=fingerprint(inventory(current.parent / "examples")))
    return identity, dict(old=prior, new=kit)


def verify_peer(t, peer):
    """Recheck the other version's actual map and netlist files after an edit."""
    args = [*ARGS, "--verify-map", peer / "netmap/stdout"]
    for fmt in FORMATS:
        args.extend(["--verify-" + fmt, peer / fmt / "stdout"])
    before = t.run("peer", *args)
    checked = json.loads(before)
    require(checked["ok"] and set(checked["verified"]) == {"map", *FORMATS}, "peer verification")
    bad = t.out / "bad-map.json"
    stale_map = read(peer / "netmap/stdout")
    del stale_map["definitions"]["Slot"]
    bad.write_bytes(encoded(stale_map))
    changed = [bad if p == peer / "netmap/stdout" else p for p in args]
    t.run("peer-stale", *changed, code=1, error="E_STALE_MAP")
    require(before == t.run("peer-restored", *args), "failed to restore peer map")
    return dict(verified=sorted(checked["verified"]), rejected="E_STALE_MAP", restored=True)


def migrate(kits, compilers, root):
    root.mkdir()
    saved = root / "saved-xdl"
    shutil.copy2(compilers["old"], saved)
    baseline = root / "baseline"
    records, peers = {}, {}
    for name in PHASES:
        role = "old" if name in ("baseline", "rollback") else "new"
        previous = dict(upgrade="baseline", rollback="upgrade").get(name)
        t = Trial(root / name, compilers[role])
        records[name] = trial(t, kits[role], root / ("fresh-cache" if name == "fresh" else "cache"),
                              baseline / "工程 A" if previous else None,
                              root / previous / "bundle.json" if previous else None, False)
        if previous:
            peers[name] = verify_peer(t, root / previous / "calls")
        if name == "baseline":
            frozen = inventory(baseline)
    shared = compare(records, kits)
    backup = Trial(root / "backup", saved)
    backup.app = baseline / "工程 A"
    replay(backup, baseline / "bundle.json", read(baseline / "bundle.json"), "saved")
    require(inventory(baseline) == frozen, "backup changed")
    result = dict(kits=kits, observations=shared, preflight=False, peers=peers,
                  phases={k: {f: v for f, v in r.items() if f not in shared} for k, r in records.items()})
    (root / "results.json").write_bytes(encoded(result))
    (root / "sha256.json").write_bytes(encoded(inventory(root)))
    require(audit(root) == result, "migration recovery audit")
    return result


def locks(compilers, root):
    prior = (HERE.parent / "stage78mask/before/XMaskMerge.xdl").read_bytes()
    result = {k: {} for k in compilers}
    for active in (True, False):
        name = "active" if active else "unused"
        app = root / name
        cache = root / (name + "-cache")
        shutil.copytree(compilers["old"].parent / "stdlib", app / "stdlib")
        if active:
            for item in ("Masked.xdl", "one.jsonl"):
                shutil.copyfile(HERE.parent / "stage78lang" / item, app / item)
            manifest = 'top="Masked"\nsource="Masked.xdl"\nlibrary_roots=["stdlib"]\n'
        else:
            (app / "Slot.xdl").write_text(legacy_slot())
            manifest = 'top="Slot"\nsource="Slot.xdl"\n[libraries]\n"old.trial"="stdlib/trial.xdl"\n'
        project = app / "xdl.toml"
        project.write_text("version=1\n" + manifest)
        lock = app / "xdl.lock"
        base = build(project, compilers["old"], cache=cache, write_lock=True)
        original = inventory(app)
        for role, exe in compilers.items():
            require(read(lock)["imports"][MASK]["sha256"] == digest(app / MASK), "mask lock missing")
            target = result[role]
            target[name + "_fault"] = stale(app, exe, prior, cache)
            clean = build(project, exe, locked=True)
            hot = build(project, exe, cache=cache, locked=True)
            require(base.artifacts == clean.artifacts == hot.artifacts, "artifact after recovery")
            if active:
                raw = subprocess.check_output([exe, "Masked.xdl", "--library-root", "stdlib",
                                               "--events", "one.jsonl"], cwd=app, timeout=20)
                first, last, status = map(json.loads, raw.splitlines())
                require(first["event"] == 1
                        and last == dict(event=2, after=dict(prior=1, direct=1, changed=0, library_value=1))
                        and status == dict(events=2, checked=0, status="ok", engine="interpreter"),
                        "unexpected mask behavior")
                target[name] = dict(first=first["after"], artifacts=fingerprint(hot.artifacts), lock=digest(lock))
            else:
                target[name] = digest(lock)
            require(inventory(app) == original, "lock or sources changed")
    return result


def editor(kits, compilers, root):
    results = {}
    for label, kit in kits.items():
        tree = root / label
        tree.mkdir(parents=True)
        revision = kit["commit"]
        subprocess.run(["tar", "-xf", "-"], cwd=tree,
                       input=git("archive", "--format=tar", revision, *TOOLS), check=True)
        runs = {}
        for key, exe in compilers.items():
            env = dict(os.environ, XDL_EDITOR_COMPILER=str(exe), PYTHONDONTWRITEBYTECODE="1")
            env.pop("PYTHONPATH", None)
            cmd = [sys.executable, "-m", "unittest", "-v", "experiments.stage81editor.test_workspace"]
            raw = subprocess.run(cmd, cwd=tree, env=env, capture_output=True, text=True, timeout=90)
            (tree / f"{key}.log").write_text(raw.stderr)
            passed = [s.split()[0] for s in raw.stderr.splitlines() if s.endswith(" ... ok")]
            require(raw.returncode == 0 and raw.stderr.strip().endswith("\nOK") and passed == list(CASES),
                    (label, key, raw.stderr[-900:]))
            runs[key] = dict(compiler=digest(exe), cases=passed)
        results[label] = dict(source=editor_source(revision), runs=runs)
    return results
