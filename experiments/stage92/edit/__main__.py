"""Replay the frozen task independently of working-directory scratch files."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .archive import HERE, LIBRARY, ROLES, digest, equal, material, verify
from .check import vectors
from .faults import EDITS, first_fault, mutate, predictions


def rows():
    cases = list(vectors())
    equal(len(cases), 3116)
    # Preserve the original oracle, including its spelling in the frozen file.
    for row in cases:
        inputs = row["inputs"]
        inputs["accept_data"] = inputs.pop("accept")
    for row, expected in zip(cases, predictions(cases), strict=True):
        equal((row.get("before"), row["expect"]), (expected["before"], expected["after"]))
    return cases


def coverage(cases):
    pins = [r["inputs"] for r in cases]
    moving = [p for p in pins if p["advance"] and not p["rst"]]
    taken = [p for p in moving if p["accept_data"]]
    return dict(samples=len(cases), resets=sum(p["rst"] for p in pins),
                stalls=sum(not (p["advance"] or p["rst"]) for p in pins),
                bubbles=len(moving)-len(taken), accepted=len(taken),
                distinct_raw=len({p["raw"] for p in taken}),
                distinct_full_mask=len({p["raw"] for p in taken if p["mask"] == 255}))


def replay(work, exe, role, cases, frozen):
    directory = Path("target/stage92") / role
    (work / directory).mkdir(parents=True)
    roots = [] if role == "manual" else ["--library-root", "experiments/stage92/candidate"]

    def run(filename, *args, fail=False):
        p = subprocess.run([exe, directory / filename, *roots, *args], cwd=work,
                           capture_output=True, timeout=30)
        if p.returncode != int(fail):
            raise ValueError(p.stderr[:600])
        return p

    identical = {}
    for stage in ("first", "second", "final"):
        filename = stage+".xdl"
        (work / directory / filename).write_bytes(material(role, filename))
        result = run(filename, "--emit", "v", fail=stage == "first")
        if stage == "first":
            equal(result.stdout, b"")
            equal(b"E_NAME:" in result.stderr and b"accept" in result.stderr, True)
        else:
            equal(b"module PatchPipe(" in result.stdout, True)
        identical[stage] = (result.stdout+result.stderr == material(role, stage+".log"))
        if frozen:
            equal(identical[stage], True)

    graph = json.loads(run("final.xdl", "--emit", "source-graph").stdout)
    modules = {"XRoundEven": "std.numeric", "XDelay": "std.queues", "XMaskMerge": "std.bits"}
    imports = {b["key"] for b in graph["bindings"] if b["source"] == str(directory / "final.xdl")}
    equal(imports, set(modules.values()) if role == "usinglib" else set())
    hashes = {f["name"]: f["sha256"] for f in graph["files"]
              if f["name"] in modules and f.get("key") == modules[f["name"]] and f["public"]}
    equal(set(hashes), set(modules) if role == "usinglib" else set())
    result = run("final.xdl", "--sim", "stim.jsonl")
    notices = result.stderr.decode().splitlines()
    for line in notices:
        equal("NOTICE N_UNVERIFIED_PARAMS" in line, True)
    if frozen:
        equal(len(notices), int(role == "usinglib"))
        if notices:
            equal("PatchPipe.pipe" in notices[0], True)
    ticks = [json.loads(line) for line in result.stdout.splitlines()]
    equal(ticks.pop(), dict(engine="interpreter", samples=3116, checked=3116, status="ok"))
    for i, (tick, row) in enumerate(zip(ticks, cases, strict=True), 1):
        equal(tick, dict(sample=i, before=row.get("before"), after=row["expect"]))

    text = material(role, "final.xdl").decode()
    failures = {}
    for fault in EDITS:
        predicted = first_fault(cases, fault)
        (work / directory / "bad.xdl").write_text(mutate(text, role, fault))
        bad = run("bad.xdl", "--sim", "stim.jsonl", fail=True)
        equal(len(bad.stdout.splitlines()), predicted["sample"]-1)
        equal(b"NOTICE" in bad.stderr, False)
        match = re.search(r"E_MISMATCH: sample (\d+) phase=after signal=(\w+) expected=(\d+) actual=(\d+)",
                          bad.stderr.decode())
        if not match:
            raise ValueError(bad.stderr[:400])
        sample, pin, wanted, actual = match.groups()
        equal((int(sample), int(wanted), int(actual)),
              (predicted["sample"], predicted["expected"][pin], predicted["actual"][pin]))
        equal(wanted != actual, True)
        failures[fault] = dict(sample=int(sample), pin=pin, expected=int(wanted), actual=int(actual))
    return dict(compilation_log_matches=identical, notices=notices, modules=hashes,
                trace=digest(result.stdout), first_faults=failures)


def audit(compiler, library):
    archive = verify()
    cases = rows()
    root = library.resolve(strict=True)
    frozen = root == LIBRARY.resolve()
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        mount = work / "experiments/stage92/candidate"
        mount.parent.mkdir(parents=True)
        mount.symlink_to(root, target_is_directory=True)
        (work / "stim.jsonl").write_text("".join(json.dumps(r)+"\n" for r in cases))
        runs = {role: replay(work, compiler.resolve(), role, cases, frozen) for role in ROLES}
    for key in ("trace", "first_faults"):
        equal(runs["manual"][key], runs["usinglib"][key])
    modules = runs["usinglib"].pop("modules")
    equal(runs["manual"].pop("modules"), {})
    return dict(archive=archive, coverage=coverage(cases), frozen_library=frozen,
                modules=modules, replay=runs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--library-root", type=Path, default=LIBRARY)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    report = audit(args.compiler, args.library_root)
    frozen = report["frozen_library"]
    if args.report:
        args.report.write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    elif frozen:
        equal(report, json.loads((HERE / "results.json").read_text()))
    print("Frozen library" if frozen else "Replacement library replay", report["coverage"])
    for role, run in report["replay"].items():
        print(role, len(run["first_faults"]), "faults,", len(run["notices"]),
              "notices, historical compilation logs matched", run["compilation_log_matches"])


if __name__ == "__main__":
    main()
