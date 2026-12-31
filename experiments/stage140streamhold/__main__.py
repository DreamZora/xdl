"""Replay the journal and the two unmodified submissions at the pins."""
import argparse
from collections import Counter
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.holdout import submitted
from experiments.stage7a.runner import invoke, success
from experiments.stage8c import bench, hardware
from experiments.stage8c.simulation import trace
from .oracle import journal

HERE = Path(__file__).resolve().parent
CONFIGS = ((3, 2), (1, 4), (4, 4))
COMPONENTS = dict(collect="gather", path="crossing", spread="scatter")
FAULTS = {
    "swap": [
        ("gather", "array_set(held, index,", "array_set(held, index == 0 ? 1 : (index == 1 ? 0 : index),"),
    ],
    "repeat": [
        ("scatter", "active & dst.ready", "active & dst.ready & (index != N - 1)"),
    ],
    "edge": [
        ("scatter", "rising(clk)", "falling(clk)"),
        ("crossing", "rising(clk_dst)", "falling(clk_dst)"),
        ("journal", "rising(rx)", "falling(rx)"),
    ],
}
FIRST = {
    "swap": (45, "source_word", 2302914, 2343459),
    "repeat": (206, "posted", 0, 1),
    "edge": (43, "posted", 0, 1),
}


def vectors(work, events):
    (work / "events.jsonl").write_text("".join(
        json.dumps(dict(inputs=pins, expect=expected)) + "\n" for pins, expected in events))


def simulate(work, cmd, design, events, fault=None):
    options = ["--events", "events.jsonl", "--batch-size", "127"]
    trace(invoke(work, cmd, *options), design, events, False, fault)
    if fault is None:
        trace(invoke(work, cmd, *options, "--known-bits"), design, events, True, None)


def size(work):
    unit = json.loads((work / "mapped.json").read_text())["modules"]["journal"]
    counts = Counter(c["type"] for c in unit["cells"].values())
    ff = sum(n for kind, n in counts.items() if "DFF" in kind)
    return dict(ff=ff, logic=sum(counts.values()) - counts["$scopeinfo"] - ff)


def replay(work, cmd, design, events, fault=None):
    bench.prepare(work, design, events)
    results = {}
    for target, name in hardware.FILES.items():
        success(invoke(work, cmd, "--emit", target, "-o", name))
        hardware.replay(work, design, events, target, fault)
        results[target] = size(work)
    return results


def check_instances(work, cmd, ns):
    ir = json.loads(success(invoke(work, cmd, "--emit", "ir")))
    defs = ir["definitions"]
    actual = {k: defs[v["definition"]]["module"] for k, v in defs["journal"]["instances"].items()}
    expected = {k: f"{ns}$stream$${value}" for k, value in COMPONENTS.items()}
    if actual != expected or len(defs) != 4:
        raise ValueError(f"unexpected instances: {actual}")


def defects(work, cmd, design, events, ns):
    failed = invoke(work, cmd[:-1] + ["D=3"], "--emit", "ir")
    if (failed.returncode != 1 or failed.stdout or "E_CHANNEL:" not in failed.stderr
            or "journal.path" not in failed.stderr):
        raise ValueError(f"expected rejection of D=3 at journal.path: {failed.stderr}")
    top = work / "journal.xum"
    original = top.read_text()
    top.write_text(original.replace("Batch", "Group"))
    renamed = invoke(work, cmd, "--emit", "ir")
    if (renamed.returncode != 1 or renamed.stdout or "E_TYPE:" not in renamed.stderr
            or "Batch" not in renamed.stderr or "Group" not in renamed.stderr):
        raise ValueError(f"expected incompatible array names: {renamed.stderr}")
    top.write_text(original)
    for name, changes in FAULTS.items():
        originals = {}
        for module, before, after in changes:
            file = work / "journal.xum" if module == "journal" else (
                work / "lib" / ns / ("stream" if ns == "std" else "") / f"{module}.xum")
            source = file.read_text()
            if source.count(before) != 1:
                raise ValueError(f"{name}: missing or ambiguous {before}")
            originals[file] = source
            file.write_text(source.replace(before, after))
        simulate(work, cmd, design, events, FIRST[name])
        replay(work, cmd, design, events, FIRST[name])
        for path, original in originals.items():
            path.write_text(original)
        simulate(work, cmd, design, events)


def check(xumi, lib, ns, arm, upgraded, n, d, work):
    folder = submitted(HERE / "submissions") / arm / "1" if upgraded else HERE / arm
    text = (folder / "journal.xum").read_text()
    cmd = [xumi, "journal.xum"]
    if arm == "typed":
        shutil.copytree(lib, work / "lib")
        cmd += ["--library-root", "lib"]
        text = text.replace("import trial.stream", f"import {ns}.stream")
    (work / "journal.xum").write_text(text)
    cmd += ["-P", f"N={n}", "-P", f"D={d}"]
    if arm == "typed":
        check_instances(work, cmd, ns)
    if upgraded and (n, d) == CONFIGS[0]:
        design, events, _ = journal(n, d, upgrade=True, public=True)
        vectors(work, events)
        simulate(work, cmd, design, events)
    design, events, counts = journal(n, d, upgrade=upgraded)
    vectors(work, events)
    if not upgraded and arm == "typed" and (n, d) == CONFIGS[0]:
        defects(work, cmd, design, events, ns)
    simulate(work, cmd, design, events)
    return dict(events=len(events), counts=counts, cells=replay(work, cmd, design, events))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("compiler", type=Path)
    cli.add_argument("--std", type=Path, help="use the admitted standard library instead of trial")
    args = cli.parse_args()
    lib = args.std or HERE.parent / "stage140stream/lib"
    ns = "std" if args.std else "trial"
    for upgraded in (False, True):
        for n, d in CONFIGS:
            for arm in ("typed", "plain"):
                with TemporaryDirectory() as tmp:
                    result = check(args.compiler.resolve(), lib.resolve(), ns, arm, upgraded, n, d, Path(tmp))
                    print(json.dumps(dict(arm=arm, bits=10 if upgraded else 8, n=n, d=d, **result)))


if __name__ == "__main__":
    main()
