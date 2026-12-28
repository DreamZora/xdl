"""Replay both four-phase upgrades and isolate the only changed library file."""
from contextlib import chdir
from itertools import product
import json
import shutil
import subprocess

from xdl_tools.coverage import require
from xdl_tools.project import ProjectError, build, digest, encoded
from ..editor.test_server import LspClient, span
from ..stage76 import PHASES, Trial, fingerprint, inventory
from ..stage76.__main__ import compare, run, trial
from ..stage76.audit import audit, check_processes
from ..stage76.protocol import replay
from ..stage76.recovery import edit
from ..stage81editor import TOP, prepare
from . import HERE, MASK, MEMBER, ROOT, history, old_and_new, read
from .library import legacy_slot


def normalize(out, phase, record):
    """Reconcile the new mask bytes only after checking the exact declaration and other files."""
    old = history()["observations"]
    catalog = read(out / phase / "catalog.json")
    files = inventory(out / phase / "工程 A")
    require({k: fingerprint(v) for k, v in catalog.items()} == record["catalog"]
            and fingerprint(files) == record["project"], "changed migration files")
    before, after = old_and_new()
    require(catalog[MEMBER]["sha256"] == (after if phase in ("upgrade", "fresh") else before),
            "wrong installed catalog")
    require(files[MASK] == (after if phase == "fresh" else before), "wrong project library")
    catalog[MEMBER]["sha256"] = files[MASK] = before
    require({k: fingerprint(v) for k, v in catalog.items()} == old["catalog"]
            and fingerprint(files) == old["project"], "undeclared signature, project or lock change")
    return record | dict(catalog=old["catalog"], project=old["project"])


def chain(preview, old, new, identity, work):
    prior = history()
    root = work / "preview-rc1"
    require(run(preview, old, root) == audit(root) == prior, "preview migration drift")
    kits = dict(old=identity["kits"]["rc1"], new=identity["kits"]["rc2"])
    root = work / "rc1-rc2"
    root.mkdir()
    reserved = root / "saved-xdl"
    shutil.copy2(old, reserved)
    baseline = root / "baseline"
    records = {}
    result = dict(preview=fingerprint(prior), phases={})
    for phase in PHASES:
        legacy = phase in ("baseline", "rollback")
        previous = dict(upgrade="baseline", rollback="upgrade").get(phase)
        t = Trial(root / phase, old if legacy else new)
        cache = root / ("fresh-cache" if phase == "fresh" else "cache")
        record = trial(t, kits["old" if legacy else "new"], cache,
                       baseline / "工程 A" if previous else None,
                       root / previous / "bundle.json" if previous else None, False)
        check_processes(t.out, record)
        records[phase] = normalize(root, phase, record)
        require(record["added"] == prior["phases"]["upgrade"]["added"], "changed binding coordinates")
        result["phases"][phase] = {k: record[k] for k in ("compiler", "bundle", "cache", "previous",
                                                          "added", "project", "lock")}
        result["phases"][phase]["catalog"] = fingerprint(record["catalog"])
        if phase == "baseline":
            frozen = inventory(baseline)
    require(compare(records, kits) == prior["observations"], "unexpected protocol change")
    restored = Trial(root / "restore", reserved)
    restored.app = baseline / "工程 A"
    replay(restored, baseline / "bundle.json", read(baseline / "bundle.json"), "backup")
    require(inventory(baseline) == frozen and digest(reserved) == kits["old"]["compiler"], "backup changed")
    result["observations"] = fingerprint(prior["observations"])
    (root / "results.json").write_bytes(encoded(result))
    (root / "sha256.json").write_bytes(encoded(inventory(root)))
    return result


def stale(work, exe, data, cache):
    refusals = {}
    with edit(work / MASK, data):
        before = inventory(work)
        for locked, directory in product((True, False), (cache, None)):
            try:
                build(work / "xdl.toml", exe, cache=directory, locked=locked)
            except ProjectError as error:
                require(error.code == "E_LOCK" and error.context["changed"] == ["imports", MASK, "sha256"]
                        and inventory(work) == before, "wrong lock refusal or mutation")
                mode = ("locked" if locked else "default") + ("-hot" if directory else "-cold")
                refusals[mode] = error.code
            else:
                raise ValueError("accepted a stale XMaskMerge")
    return refusals


def unused_dependency(old, new, out):
    """The old index locks the unused mask file. A narrow std.flow binding does not."""
    out.mkdir()
    shutil.copytree(old.parent / "stdlib", out / "stdlib")
    (out / "Slot.xdl").write_text(legacy_slot())
    manifest = out / "xdl.toml"
    manifest.write_text('version=1\ntop="Slot"\nsource="Slot.xdl"\n'
                        '[libraries]\n"old.trial"="stdlib/trial.xdl"\n')
    lock = out / "xdl.lock"
    cache = out.parent / "legacy-cache"
    before = build(manifest, old, write_lock=True, cache=cache)
    saved = lock.read_bytes()
    original = read(lock)
    first, second = old_and_new()
    require(original["imports"][MASK]["sha256"] == first, "missing unused export")
    refused = stale(out, new, (new.parent / MASK).read_bytes(), cache)
    with edit(out / MASK, (new.parent / MASK).read_bytes()), edit(lock, saved):
        current = build(manifest, new, write_lock=True, cache=cache)
        change = digest(lock)
        original["imports"][MASK]["sha256"] = second
        require(read(lock) == original and current.artifacts == build(manifest, new, locked=True).artifacts,
                "unexpected dependency or stale cache")
        require(all(before.artifacts[fmt] == current.artifacts[fmt] for fmt in ("sv", "v", "signature")),
                "inactive mask changed generated hardware")
    require(before.artifacts == build(manifest, old, locked=True, cache=cache).artifacts, "legacy restore")
    return dict(old=digest(lock), new=change, rtl=fingerprint([before.artifacts[k] for k in ("sv", "v")]),
                refused=refused)


def mask_upgrade(old, new, out):
    out.mkdir()
    cache = out / "cache"
    result = {}
    lib = "stdlib"
    source = HERE.parent / "stage78lang"
    for phase, exe, kit, relock in (("old", old, old, True), ("compiler", new, old, False),
                                    ("migrate", new, new, True), ("fresh", new, new, True),
                                    ("rollback", old, old, False)):
        work = out / phase
        upgraded = kit == new
        expected = old_and_new()[int(upgraded)]
        if phase in ("old", "fresh"):
            work.mkdir()
            shutil.copytree(kit.parent / lib, work / lib)
            for name in ("Masked.xdl", "one.jsonl"):
                shutil.copyfile(source / name, work / name)
            (work / "xdl.toml").write_text('version=1\ntop="Masked"\nsource="Masked.xdl"\n'
                                           'library_roots=["stdlib"]\n')
        else:
            shutil.copytree(out / "old", work)
        manifest = work / "xdl.toml"
        lock = work / "xdl.lock"
        if phase == "migrate":
            result["forward"] = stale(work, exe, (new.parent / MASK).read_bytes(), cache)
            shutil.copyfile(new.parent / MASK, work / MASK)
        if relock:
            build(manifest, exe, write_lock=True)
        before = inventory(work)
        hot = build(manifest, exe, cache=cache, locked=True)
        cold = build(manifest, exe, locked=True)
        require(hot.artifacts == cold.artifacts and hot.report["compiler_sha256"] == digest(exe)
                and read(lock)["imports"][MASK]["sha256"] == expected == digest(work / MASK)
                and inventory(work / lib) == inventory(kit.parent / lib), "wrong locked library")
        raw = subprocess.check_output([exe, "Masked.xdl", "--library-root", lib,
                                       "--events", "one.jsonl"], cwd=work, timeout=20)
        first, second, status = map(json.loads, raw.splitlines())
        require(first == dict(event=1, after=dict(prior=None, direct=1, changed=None,
                                                   library_value=1 if upgraded else None))
                and second == dict(event=2, after=dict(prior=1, direct=1, changed=0, library_value=1))
                and status == dict(status="ok", engine="interpreter", checked=0, events=2),
                "incorrect F47 behavior")
        if phase == "migrate":
            result["reverse"] = stale(work, exe, (old.parent / MASK).read_bytes(), cache)
        require(inventory(work) == before, "changed project")
        result[phase] = dict(lock=digest(lock), artifacts=fingerprint(hot.artifacts), first=first["after"])
    require(result["old"] == result["compiler"] == result["rollback"]
            and result["migrate"] == result["fresh"] and result["old"]["lock"] != result["fresh"]["lock"]
            and result["old"]["artifacts"] != result["fresh"]["artifacts"], "mask migration drift")
    result["unused"] = unused_dependency(old, new, out / "legacy")
    return result


def editor(old, new, revision, folder):
    """Start the historical and candidate LSP with their own Python source in separate directories."""
    results = {}
    for label, rev in (("rc1", history()["kits"]["new"]["commit"]), ("rc2", revision)):
        tree = folder / label
        tree.mkdir(parents=True)
        with (tree / "tools.tar").open("wb") as archive:
            subprocess.run(["git", "archive", "--format=tar", rev, "xdl_tools"], cwd=ROOT,
                           stdout=archive, check=True)
        subprocess.run(["tar", "-xf", "tools.tar"], cwd=tree, check=True)
        tools = tree / "xdl_tools"
        result = dict(source=digest(tools / "editor/diagnostics.py"))
        if label == "rc2":
            require(result["source"] == digest(ROOT / "xdl_tools/editor/diagnostics.py"), "wrong editor source")
        for tool, exe in (("rc1", old), ("rc2", new)):
            client = LspClient()
            client.setUp()
            try:
                prepare(client.root)
                uri = (client.root / "Top.xdl").as_uri()
                with chdir(tree):
                    client.start("--project", client.root / "xdl.toml", compiler=exe)
                client.open(uri, TOP)
                issues = client.diagnostics(uri, 1)
                client.shutdown()
                observed = [(issue["code"], issue["range"]) for issue in issues]
                require(observed == ([("E_IMPORT", span(0, 7, 18))] if label == "rc1" else []),
                        "unexpected F51 diagnostic")
                result[tool] = issues
            finally:
                client.doCleanups()
        results[label] = result
    return results
