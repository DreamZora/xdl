"""Replay the published scan-line project, preserving failures and retries."""
from argparse import ArgumentParser
from collections import Counter
import json
import os
from pathlib import Path
import platform
import sys
import traceback

from ...fresh.run import Kit, SOURCE, SEEDS, edit, emit
from .decode import check, events
from .delivery import corrupt, implement
from .rank import BASE, REVISION, Task

FROZEN = "9f16e7eb1901a6826a808f753ea971db57f4e80c436a05d2d6306ac09f725f31"
SEALED = "4a8d7232615f86818b7031b66689aa549529e3d9a04a937db5b01a778a19cc4a"
FLECK = Path(__file__).resolve().parent / "fleck"
CONFIGS = {None: "balanced-2", "print": "balanced-2", "preview": "area-1", "inspection": "timing-2"}


def settings(config, revised=False):
    opt = "timing-1" if revised and config == "inspection" else CONFIGS[config]
    return dict(revision=REVISION, opt=opt, source="project" if config in (None, "print") else "config")


def trace(dest, kit, files, wrong=False):
    vectors = list(events())
    rows = [json.loads(line) for line in files["dots.jsonl"].splitlines()]
    check(rows == [dict(inputs=x, expect=y) for x, y in vectors], "scan differs from contract")
    # Capture actual pin values for the wrong draft too, instead of aborting at
    # the first mismatch. Run the full sealed JSONL as-is on the original and retry.
    if wrong:
        files = {**files, "ink_span.xum": edit(files["ink_span.xum"], "&", "^"),
                 "dots.jsonl": "".join(json.dumps(dict(inputs=x))+"\n" for x, _ in vectors)}
    result = kit.invoke(dest, files, ["line_head.xum", "--lib", "sample_pair.xum",
                                      "--lib", "ink_span.xum", "--events", "dots.jsonl",
                                      "--engine", kit.engine])
    data = list(map(json.loads, result.splitlines()))
    end = data.pop()
    check(end == dict(status="ok", engine=kit.engine, events=27, checked=0 if wrong else 27), end)
    differences = []
    for n, (row, (_, want)) in enumerate(zip(data, vectors, strict=True), 1):
        check(row["event"] == n, row)
        if row["after"] != want:
            differences.append(dict(index=n, actual=row["after"], expected=want))
    if wrong:
        check(differences and differences[0]["index"] == 5 and
              differences[0]["actual"] == dict(echo=1, solid=0), differences[:1])
    else:
        check(not differences, differences[:1])
    return dict(receipt=end, first_difference=differences[:1])


def matrix(dest, kit, files):
    out = kit.command(dest, files, "project", "checks.toml", "--events", "--matrix")
    check(out["status"] == "passed" and out["order"] == ["print", "preview", "inspection"], out["order"])
    for name, row in out["configs"].items():
        check(row["implementation"] == settings(name) and not row["comparison"]["changed"]
              and row["units"]["@root"]["traces"]["acetate"]["checked"] == 27, name)
    return out["order"]


def lock(dest, kit, files, revised):
    kit.lock(dest, files)
    actual = json.loads((dest/"work/xumi.lock").read_bytes())["implementation"]
    expected = dict(opt=CONFIGS[None], revision=REVISION,
                    config={k: settings(k, revised)["opt"] for k in ("preview", "inspection")})
    check(actual == expected, actual)
    return actual


def plan(dest, kit, files, config, revised):
    selector = ["--config", config] if config else []
    out = kit.command(dest, files, "project", "xumi.toml", "--locked", "--plan", *selector)
    check(out["implementation"] == settings(config, revised), out["implementation"])
    return out["implementation"]


def project(kit):
    design = {p.name: p.read_text() for p in FLECK.iterdir()
              if p.suffix in (".xum", ".xumt") or p.name == "xumi.toml"}
    full = {**design, "checks.toml": (FLECK/"checks.toml").read_text(),
            "dots.jsonl": (FLECK/"dots.jsonl").read_text()}
    for name in ("scan", "wrong", "restore"):
        kit.run("source/"+name, trace, kit, full, name == "wrong")
    kit.run("source/matrix", matrix, kit, full)
    invalid = {**design, "xumi.toml": edit(design["xumi.toml"], "area-1", "area-4")}
    kit.run("plan/bad-sibling", kit.command, invalid, "project", "xumi.toml", "--plan",
            "--config", "inspection", reject=("E_MANIFEST",))
    kit.run("plan/restored", kit.command, design, "project", "xumi.toml", "--plan", "--config", "inspection")
    physical = {SOURCE: (FLECK/"copper/device.toml").read_text(),
                "pins.json": (FLECK/"pins.json").read_text()}
    kit.run("device", kit.command, {SOURCE: physical[SOURCE]}, "device", "check", "data")
    locked = {}
    for name, revised in (("original", False), ("revised", True)):
        files = dict(design)
        if revised:
            files["xumi.toml"] = edit(files["xumi.toml"], "timing-2", "timing-1")
        key = name+"/lock"
        if kit.run(key, lock, kit, files, revised):
            files["xumi.lock"] = (kit.out/key/"work/xumi.lock").read_bytes()
            locked[name] = {**files, **physical}
        for config in CONFIGS:
            label = name+"/plan-"+(config or "root")
            if name in locked:
                kit.run(label, plan, kit, files, config, revised)
            else:
                kit.blocked(label, key)
    return {**design, **physical}, locked


def sequence(kit, files, locks, seed):
    prefix = str(seed)+"/"

    def run(name, opt, task=Task(), *, design=files, same=None, retry=None, **kwargs):
        return kit.run(prefix+name, implement, kit, design, seed, opt, task,
                       same=prefix+same if same else None, retry=prefix+retry if retry else None, **kwargs)

    def plans(label, design, revised=False):
        for config in CONFIGS:
            choice = settings(config, revised)
            run(label+"-"+(config or "root"), choice["opt"], design=design,
                config=config, source=choice["source"], same=choice["opt"])

    legacy = {**files, "xumi.toml": "".join(line for line in files["xumi.toml"].splitlines(keepends=True)
                                           if not line.startswith(("[implementation]", "opt =", "implementation =")))}
    run("legacy", None, design=legacy, config=None)
    for opt in BASE:
        run(opt, opt)
    plans("unlocked", files)
    run("retract", "timing-2", source="config", same="timing-2")
    for name, opt, extra, reason in (("unknown", "turbo-1", (), "turbo-1"),
                                     ("level", "area-4", (), "area-4"),
                                     ("repeated", "area-2", ("--opt", "timing-3"), "--opt")):
        run(name, opt, extra=extra, reject=("E_IMPLEMENT", reason))
        run(name+"-restore", "timing-2", source="config", retry=name, same="timing-2")

    if "original" in locks:
        old = locks["original"]
        plans("locked", old)
        run("override", "balanced-1", design=old, reject=("E_LOCK", "--opt"))
        run("override-restore", "timing-2", source="config", design=old, retry="override", same="timing-2")
        stale = {**old, "xumi.toml": edit(old["xumi.toml"], "timing-2", "timing-1")}
        run("stale", "timing-1", source="config", design=stale,
            reject=("E_LOCK", "implementation", "inspection"))
        run("stale-restore", "timing-2", source="config", design=old, retry="stale", same="timing-2")
    else:
        kit.blocked(prefix+"locked", "original/lock")
    if "revised" in locks:
        plans("relocked", locks["revised"], True)
        if "original" in locks:
            plans("reverted", locks["original"])
    else:
        kit.blocked(prefix+"relocked", "revised/lock")

    for opt in BASE:
        run("tight-"+opt, opt, Task(220))
        run("only-"+opt, opt, Task(1570), same="timing-3")
        run("late-"+opt, opt, Task(1571), reject=("no eligible candidate", "negative slack"))
        run("restore-"+opt, opt, retry="late-"+opt, same=opt)
    for label, task, reject in (
        ("gap", Task(gap=True), ()), ("reserve", Task(capacity=26), ()),
        ("hold", Task(hold=36), ("no eligible candidate", "negative slack")),
        ("joint", Task(1570, 26), ("no eligible candidate", "negative slack")),
    ):
        run(label, "timing-3", task, reject=reject)
        run(label+"-restore", "timing-3", same="timing-3", retry=label if reject else None)
    reference = prefix+"balanced-2"
    for damage in ("table", "open", "short", "dominated"):
        key = prefix+"image-"+damage
        if reference in kit.images:
            kit.run(key, corrupt, kit.images[reference], damage)
        else:
            kit.blocked(key, reference)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("--jit", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    record = dict(scope="public_regression", revision=os.environ["GITHUB_SHA"],
                  independent_trial=dict(frozen=FROZEN, sealed=SEALED, runs=["53197065018"]),
                  run=os.environ["GITHUB_RUN_ID"], attempt=os.environ["GITHUB_RUN_ATTEMPT"],
                  host=platform.platform(), python=sys.version, seeds=SEEDS, builds={})
    images = {}
    for label, path, engine in (("default", args.xumi, "interpreter"), ("static-orc", args.jit, "orc")):
        kit = Kit(path, args.out/label, engine)
        try:
            files, locks = project(kit)
            for seed in SEEDS:
                sequence(kit, files, locks, seed)
        except Exception:
            kit.cases["harness"] = dict(status="failed", reason=traceback.format_exc())
        images[label] = kit.images
        count = Counter(row["status"] for row in kit.cases.values())
        failed = [k for k, row in kit.cases.items() if row["status"] == "failed"]
        ok = count["passed"] == len(kit.cases) and bool(kit.images)
        first = failed[0] if failed else None
        record["builds"][label] = dict(status="passed" if ok else "failed", counts=count,
                                       first_failure=first, decoded=len(kit.images),
                                       diagnostic=kit.cases[first]["reason"] if first else None)
        emit(kit.out/"cases.json", kit.cases)
        print(label, record["builds"][label], flush=True)
    a, b = images.values()
    record["different"] = sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))
    passed = not record["different"] and all(r["status"] == "passed" for r in record["builds"].values())
    record["status"] = "passed" if passed else "failed"
    emit(args.out/"summary.json", record)
    if not passed:
        raise SystemExit("F97 incomplete: see summary.json, cases.json and per-case raw evidence")


if __name__ == "__main__":
    main()
