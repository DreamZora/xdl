"""Score real V1 observations and unmodified public repairs independently of assist."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.round4 import repair
from xumi_tools.assist import assess, Diagnostic, digest
from ..legacy_release import ROOT as V1
from . import fixture


ROOT = Path(__file__).resolve().parents[2]
# Check a specific signal field, not merely the source line. Bit zero is LSB.
SITES = {
    "Store.xdl": ("Store.strb", 0),
    "Mask.xdl": ("Store.lane.select_out", 1),
    "Join.xdl": ("Pair.merge.offer", 0),
    "Slot.xdl": ("Pair.aw.valid", 0),
    "Dot.xdl": ("Tile.upper.right", 16),
    "Tile.xdl": ("Tile.lower.a", 0),
    "Cursor.xdl": ("Readout.seq.ending", 0),
    "Readout.xdl": ("Readout.done", 0),
}


def repairs(compiler, work, task):
    args, patches = fixture(work, task)
    first = assess(compiler, **args, capture=work/"fault.json")
    sim = first["simulation"]
    old = ROOT/"experiments/stage12b/results.json"
    previous = json.loads(old.read_text())["reports"][task]
    fault = previous["faults"]["public"]
    if (not first["reproduced"] or first["stimulus"] != previous["stimulus"]
            or [sim["first"][f] for f in ("sample", "phase", "signal", "expected", "actual")] != fault["first"]):
        raise ValueError(f"{task} first mismatch changed")
    record = {key: sim[key] for key in ("samples", "observations", "differences", "omitted_groups", "first")}
    record.update(patches={}, drivers=len(sim["possible_drivers"]), groups=len(sim["witnesses"]),
                  stimulus=first["stimulus"])
    for file, patch in patches.items():
        archived = patch.name
        report = assess(compiler, **args, replace={file: patch})
        candidate = report["candidate"]
        if (report["simulation"] != sim or not candidate["resolved"]["count"] or not candidate["differences"]
                or digest(patch) != previous["corrected"][archived]):
            raise ValueError(f"{file.name} wrong partial repair")
        fixed = candidate["resolved"]["first"]
        name, bit = SITES[archived]
        driver = sim["possible_drivers"][name]
        witness = [int(i) for i, bits in driver["witness_bits"].items()
                   if int(i) in candidate["resolved_witnesses"] and int(bits, 16) & (1 << bit)]
        if (not witness or Path(driver["driver"]["file"]) != file
                or not set(fault["edits"][archived]) & set(driver["expression_lines"])):
            raise ValueError(f"{task}: missing corresponding path or field for {file}")
        record["patches"][file.name] = dict(
            signal=name, bit=bit, group=witness[0], expression_lines=driver["expression_lines"],
            observed=sim["witnesses"][witness[0]],
            resolved=candidate["resolved"]["count"], first_resolved=fixed,
            introduced=candidate["introduced"]["count"], remaining=candidate["remaining"]["count"],
            changed_but_wrong=candidate["changed_but_wrong"], first_remaining_error=candidate["first"])
    both = assess(compiler, **args, replace=patches)
    restored = assess(compiler, **args)
    if both["candidate"]["differences"] or restored["simulation"] != sim:
        raise ValueError("failed combined repair or rollback")
    for file, replacement in patches.items():
        file.write_text(replacement.read_text())
    clean = assess(compiler, **args)["simulation"]
    if clean != {k: both["candidate"][k] for k in clean}:
        raise ValueError("clean build differed from successful overlay")
    return record


def logical_project(work):
    design = work/"examples/imports"
    shutil.copytree(V1/"examples/imports", design)
    shutil.copytree(V1/"stdlib/trial", work/"stdlib/trial")
    shutil.copy(V1/"stdlib/trial.xdl", work/"stdlib/trial.xdl")
    top = design/"AudioMeter.xdl"
    top.write_text(top.read_text().replace('import Samples from "samples.xdl"', "import audio.dsp as Sd")
                   .replace('import Alerts from "alerts.xdl"', "import events.notices as Alarm")
                   .replace("Samples.Channel", "Sd.Channel").replace("Alerts.Channel", "Alarm.Channel"))
    for source in ("samples/Channel.xdl", "samples/detail/Clip.xdl", "alerts/Channel.xdl"):
        file = design/source
        file.write_text("import common.prims as Trial\n"+file.read_text().partition("\n")[2])
    libs = {"audio.dsp": design/"samples.xdl", "events.notices": design/"alerts.xdl",
            "common.prims": work/"stdlib/trial.xdl"}
    return dict(top=top, libraries=libs, sim=top.with_suffix(".jsonl"))


def imports(compiler, work):
    args = logical_project(work)
    flags = "AudioMeter.meter.flags.held"
    report = assess(compiler, **args, path=flags, bit=0, sample=4)
    if report["simulation"]["differences"]:
        raise ValueError("logical library migration changed the public trace")
    observed = report["query"]
    if observed["source"]["public"] or observed["source"]["library"] != "Alerts":
        raise ValueError("incorrect private flag resolution")
    outputs = {(x["path"], x["bits"]) for x in observed["possible_outputs"]}
    if outputs != {("AudioMeter.pending", "0x1")}:
        raise ValueError("private state impact does not agree with the interface")
    audio = assess(compiler, **args, path="AudioMeter.audio.clip.limit.saturated", sample=4, bit=0)["query"]
    if audio["source"]["library"] != "Trial" or audio["parameters"] != dict(W=10, N=8):
        raise ValueError("wrong transitive specialization")
    bindings = [(x["key"], x["local"], x["library"]) for x in report["sources"]["bindings"]]
    expected = [("audio.dsp", "Sd", "Samples"), ("events.notices", "Alarm", "Alerts"),
                *(("common.prims", "Trial", "Trial"),)*3]
    if sorted(bindings) != sorted(expected):
        raise ValueError(f"unexpected binding paths {bindings}")
    if ([x["local"] for x in observed["matching_imports"]] != ["Alarm"]
            or [x["local"] for x in audio["matching_imports"]] != ["Sd", "Trial"]):
        raise ValueError("same-name modules confused in the query")
    bindings = [b | {k: str(Path(b[k]).relative_to(work)) for k in ("path", "source")}
                for b in report["sources"]["bindings"]]
    for entry in bindings:
        source = (work/entry["source"]).read_text().splitlines()[entry["line"]-1]
        if not source[entry["column"]-1:].startswith(entry["key"]):
            raise ValueError("binding span does not identify the import key")
    bad = dict(args["libraries"])
    del bad["common.prims"]
    try:
        assess(compiler, **(args | dict(libraries=bad)), path=flags)
    except Diagnostic as error:
        if error.detail["code"] != "E_IMPORT":
            raise
    else:
        raise ValueError("unbound key accepted")
    target = Path(observed["source"]["path"])
    good = work/"good.xdl"
    good.write_text(target.read_text())
    target.write_text(target.read_text().replace("next held = updated", "next held = 0"))
    bundle = work/"failure.json"
    broken = assess(compiler, **args, replace={target: good}, capture=bundle)
    if (broken["simulation"]["first"] != dict(sample=4, phase="after", signal="pending",
                                               expected=1, actual=0, bits="0x1")
            or broken["candidate"]["differences"] or not broken["reproduced"]):
        raise ValueError("wrong import fault or recovery")
    target.write_text(good.read_text())
    if assess(compiler, **args)["simulation"] != report["simulation"]:
        raise ValueError("rollback changed original result")
    stale = subprocess.run([compiler, "--replay-bundle", bundle, "--verify-files"],
                           text=True, capture_output=True, timeout=30)
    if not stale.returncode or json.loads(stale.stdout)["diagnostic"]["code"] != "E_STALE":
        raise ValueError("stale capture not detected")
    shutil.rmtree(work/"examples")
    shutil.rmtree(work/"stdlib")
    replay = json.loads(subprocess.check_output([compiler, "--replay-bundle", bundle], cwd=work, timeout=30))
    if replay["diagnostic"] != broken["diagnostic"] or not replay["reproduced"]:
        raise ValueError("offline replay changed")
    return dict(bindings=bindings,
                flag_sources=[str(Path(p).relative_to(work)) for p in observed["instance_sources"]],
                audio_sources=[str(Path(p).relative_to(work)) for p in audio["instance_sources"]],
                status=report["simulation"], first=broken["simulation"]["first"],
                resolved=broken["candidate"]["resolved"]["count"], stale="E_STALE", missing="E_IMPORT")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--record", type=new_report, metavar="NEW_FILE")
    args = cli.parse_args()
    compiler = args.compiler.resolve(strict=True)
    record = dict(compiler=digest(compiler), repairs={})
    for name in repair.MODULES:
        with TemporaryDirectory() as tmp:
            result = repairs(compiler, Path(tmp), name)
            record["repairs"][name] = result
            print(name, result["differences"], "mismatches", result["drivers"], "possible drivers")
    with TemporaryDirectory() as tmp:
        record["imports"] = imports(compiler, Path(tmp))
        print("AudioMeter", record["imports"]["first"], len(record["imports"]["bindings"]), "bindings")
    if digest(compiler) != record["compiler"]:
        raise ValueError("compiler changed during run")
    path = Path(__file__).with_name("results.json")
    if args.record:
        save_report(args.record, json.dumps(record, indent=2, sort_keys=True) + "\n")
    if args.verify:
        previous = json.loads(path.read_text())
        if previous["compiler"] != record["compiler"]:
            print("archive compiled with", previous["compiler"])
        if previous | {"compiler": record["compiler"]} != json.loads(json.dumps(record)):
            raise ValueError("different replay or coverage")
    print("compiler", record["compiler"])


if __name__ == "__main__":
    main()
