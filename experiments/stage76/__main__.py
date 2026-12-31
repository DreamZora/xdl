"""Validate a four-way migration using unpacked, previously approved local kits."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from . import HERE, PHASES, ROOT, Trial, fingerprint, inventory, stimulus
from .protocol import artifacts, capture, catalog, replay, simulation
from .recovery import edit, extension, processes, project, readonly

VERSIONS = {"0.6.0": "engineering-preview", "1.0.0-rc.1": "release-candidate",
            "1.0.0-rc.2": "release-candidate"}


def identify(exe, expected, preflight):
    root = exe.parent
    image = subprocess.check_output(["readelf", "-hlWd", exe], text=True, env={"LC_ALL": "C"})
    require("X86-64" in image and "INTERP" not in image and "NEEDED" not in image, "need static Linux x86-64")
    binary = digest(exe)
    lib = inventory(root / "stdlib")
    require("std/flow.xdl" in lib and "trial/XStored.xdl" in lib, "missing installed stdlib")
    record = dict(compiler=binary, stdlib=fingerprint(lib))
    if not preflight:
        release = root / "release.json"
        data = json.loads(release.read_bytes())
        require(data["channel"] == VERSIONS[expected] and data["version"] == expected
                and data["target"] == "x86_64-unknown-linux-gnu", "wrong release")
        require(inventory(root) == (data["sha256"] | {"release.json": digest(release)}),
                "modified installation")
        record.update(commit=data["commit"], release=digest(release), trial=data["trial_sha256"])
    version = subprocess.check_output([exe, "--version"], text=True, env={}, timeout=10).strip()
    require(preflight or version == "xdl " + expected, "wrong executable version")
    return dict(record, version=version)


def seed(t, old_project, preflight):
    if old_project:
        shutil.copytree(old_project, t.app)
    else:
        shutil.copytree(HERE / "project", t.app)
        shutil.copytree(t.exe.parent / "stdlib", t.app / "stdlib")
        source = t.exe.parent / "examples/stage54bind"
        if preflight and not source.is_dir():
            source = ROOT / "examples/stage54bind"
        shutil.copytree(source, t.app / "bank")
    # With an existing project these must be the preserved vectors, not regenerated inputs.
    if old_project:
        return [json.loads(line) for line in (t.app / "events.jsonl").read_text().splitlines()]
    return stimulus(t.app)


def trial(t, kit, cache, old_project, previous, preflight):
    events = seed(t, old_project, preflight)
    before = inventory(t.app)
    create = old_project is None
    built, state, faults = project(t, cache, create)
    binding, added = extension(t, create, None if preflight else kit["version"] != "xdl 0.6.0")
    signals = artifacts(t, built)
    behavior = simulation(t, events)
    current = capture(t, kit["version"])
    live = t.out / "bundle.json"
    live.write_bytes(encoded(current))
    if previous:
        replay_status = replay(t, previous, current, "previous")
    else:
        replay_status = "none"
    require(replay(t, live, current, "local") == "reproduced", "new capture did not reproduce")
    with edit(t.app / "code.hex", b"0b\na5\nff\n"):
        error = json.loads(t.run("changed-image", "--replay-bundle", live, "--verify-files", code=1))
        require(error["diagnostic"]["code"] == "E_STALE", error)
    require(replay(t, live, current, "restored") == "reproduced", "restored capture did not reproduce")
    result = dict(compiler=kit["compiler"], added=added, cache=state, previous=replay_status,
                  bundle=digest(live), catalog=catalog(t), behavior=behavior, language=signals, readonly=readonly(t),
                  failures=faults, binding=binding, diagnostic=current["diagnostic"], tools=processes(t))
    after = inventory(t.app)
    require(after == (before | {k: after[k] for k in ("xdl.lock", "bank.lock")} if create else before),
            "changed project or lock")
    require(digest(t.exe) == kit["compiler"], "changed executable")
    result.update(project=fingerprint(after), lock=after["xdl.lock"])
    (t.out / "report.json").write_bytes(encoded(result))
    return result


def compare(records, kits):
    require(set(records) == set(PHASES), "incomplete migration matrix")
    base = records["baseline"]
    variable = {"compiler", "cache", "previous", "bundle", "added"}
    for name in PHASES:
        current = records[name]
        old = name in ("baseline", "rollback")
        kit = kits["old" if old else "new"]
        require(current["compiler"] == kit["compiler"], f"wrong executable: {name}")
        other = {"upgrade": "old", "rollback": "new"}.get(name)
        expected = "none" if not other else (
            "reproduced" if kit["version"] == kits[other]["version"] else "E_BUNDLE")
        require(current["previous"] == expected, f"missing archive check: {name}")
        reuse = name == "rollback" or (name == "upgrade" and kits["old"]["compiler"] == kits["new"]["compiler"])
        require(current["cache"] == ("reused" if reuse else "rebuilt"), f"unexpected cache: {name}")
        twin = records["baseline" if old else "fresh"]
        require(current["bundle"] == twin["bundle"] and current["added"] == twin["added"],
                f"non-reproducible capture or bound coordinates: {name}")
        require(current.keys() == base.keys(), f"incomplete measurements: {name}")
        different = {k for k in base if base[k] != current[k]}
        require(not (different - variable), (name, different))
    return {k: base[k] for k in base if k not in variable}


def run(old, compiler, out, preflight=False):
    require(all(not out.is_relative_to(exe.parent) for exe in (old, compiler)), "output inside a kit")
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), f"nonempty output: {out}")
    kits = dict(old=identify(old, "0.6.0", preflight), new=identify(compiler, "1.0.0-rc.1", preflight))
    (out / "installations.json").write_bytes(encoded(dict(old=str(old), new=str(compiler), kits=kits)))
    reserved = out / "saved-xdl"
    shutil.copy2(old, reserved)
    baseline, records = None, {}
    for name in PHASES:
        original = name in ("baseline", "rollback")
        exe = old if original else compiler
        kit = kits["old" if original else "new"]
        t = Trial(out / name, exe)
        cache = out / ("fresh-cache" if name == "fresh" else "cache")
        existing = baseline if name in ("upgrade", "rollback") else None
        previous = dict(upgrade="baseline", rollback="upgrade").get(name)
        history = out / previous / "bundle.json" if previous else None
        records[name] = trial(t, kit, cache, existing, history, preflight)
        if name == "baseline":
            baseline = t.app
            frozen = inventory(t.out)
    shared = compare(records, kits)
    recovery = Trial(out / "restore-check", reserved)
    backup = json.loads((out / "baseline/bundle.json").read_bytes())
    recovery.app = baseline
    replay(recovery, out / "baseline/bundle.json", backup, "saved")
    require(inventory(out / "baseline") == frozen and digest(reserved) == kits["old"]["compiler"],
            "changed backup")
    for exe, role, version in ((old, "old", "0.6.0"), (compiler, "new", "1.0.0-rc.1")):
        require(identify(exe, version, preflight) == kits[role], "installation changed during migration")
    summary = dict(preflight=preflight, kits=kits, observations=shared,
                   phases={k: {f: v for f, v in r.items() if f not in shared} for k, r in records.items()})
    (out / "results.json").write_bytes(encoded(summary))
    (out / "sha256.json").write_bytes(encoded(inventory(out)))
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("old", "compiler", "out"):
        p.add_argument("--" + name, type=Path, required=True)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--preflight", action="store_true", help="development inputs only, never a release check")
    group.add_argument("--compare", action="store_true", help="also require the archived kit identities and results")
    args = p.parse_args()
    result = run(args.old.resolve(strict=True), args.compiler.resolve(strict=True), args.out.resolve(), args.preflight)
    if args.compare:
        require(result == json.loads((HERE / "results.json").read_bytes()), "archived release or results changed")
    print(encoded(result).decode(), end="")


if __name__ == "__main__":
    main()
