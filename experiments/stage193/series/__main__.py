"""Compare successive edits on two actual systems and a complete timing model."""
from argparse import ArgumentParser
import os
from pathlib import Path
import traceback

from experiments.evidence_output import new_report, save_report
from experiments.stage175.native.verify import require
from experiments.stage183.physical import native_images as meter
from experiments.stage193.__main__ import PARTS, version
from . import lanes, paths, toll
from .driver import Edit, read, run, save


def audit_steps():
    top = "physical/build.toml"
    return [
        Edit("original", top, reason="initial", checkpoint=True),
        Edit("triple", top),
        Edit("repin", top, reason="pins"),
        Edit("wrong_package", top, reject="target part/package mismatch"),
        Edit("retry", top, reason="unchanged"),
        Edit("restored", top, reason="pins"),
    ]


def stage_audit(edit, inputs, data):
    part = data.name.split("-")[0]
    meter.inputs(inputs, part, "repin" if edit.name == "retry" else edit.name)


def audit_replay(part, row):
    result = meter.replay(part, row)
    if row.name in meter.FIRST:
        result.update(meter.replay(part, row, wrong=True))
    result["graph"] = meter.graph(part, row, 1)
    return result


def physical(exe, out, part, name):
    data = meter.device_data(part)
    folder = out / name
    steps, stage = (toll.jobs(), toll.stage) if name == "toll" else (audit_steps(), stage_audit)
    results = run(exe, {"base": data}, folder, steps, stage)
    for arm in ("clean", "live"):
        for edit, observation in zip(steps, results["rows"], strict=True):
            if edit.reject:
                continue
            row = folder / arm / edit.name
            print("Readback:", name, arm, edit.name, flush=True)
            observed = (toll.replay(row, data, edit) if name == "toll" else audit_replay(part, row))
            save(row / "readback.json", observed)
            observation[arm] = observed
        if name == "audit":
            meter.compare(folder / arm)
        for file in ("image.bit", "layout.json", "circuit.json"):
            a, b = (folder / arm / step / "chip" / file for step in ("original", "restored"))
            require(a.read_bytes() == b.read_bytes(), (arm, name, file, "undo"))
        initial = read(folder / arm / "original/chip/report.json")
        restored = read(folder / arm / "restored/chip/report.json")
        require(initial["timing_analysis"] == restored["timing_analysis"], (arm, name, "timing"))
    results["timing"] = paths.audit(folder, data, steps)
    return results


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("family", choices=PARTS)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    exe = args.xumi.resolve(strict=True)
    out = args.out.resolve()
    out.mkdir()
    part = PARTS[args.family]
    summary = dict(revision=version("git", "rev-parse", "HEAD"), compiler=version(exe, "--version"),
                   family=args.family, seed=1, board="not_run", signoff="not_verified",
                   data=(Path(os.environ["DATA_ROOT"]) / "SOURCES").read_text(), failures={})
    for name in ("lanes", "audit", "toll"):
        try:
            result = (lanes.exercise(exe, out) if name == "lanes"
                      else physical(exe, out, part, name))
            summary[name] = result
            save(out / name / "summary.json", result)
        except Exception as exc:
            summary["failures"][name] = str(exc)[:1024]
            save_report(new_report(out / f"{name}.log"), traceback.format_exc())
            traceback.print_exc()
    save(out / "summary.json", summary)
    require(not summary["failures"], summary["failures"])


if __name__ == "__main__":
    main()
