"""Run a private, offline comparison with archived TD transfers."""
import argparse
import json
import os
from pathlib import Path

from ....evidence_output import save_report
from ....stage133bind.sandbox import libs
from ...td.reports import require
from ...tdclock.mesh import inspector
from ...tdpins.compare import run
from ..joint import CASES, mount

HERE = Path(__file__).resolve().parent
REVISION = "b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    archive = args.archive.resolve(strict=True)
    carry = archive/"tdcarry"
    out = args.out.resolve()
    require(out.parent == carry and out.name.startswith("connected-"), "private output")
    require(os.sched_getaffinity(0) == {3}, "taskset -c 3")
    kit = archive/"eg4-53313691404"
    require((kit/"revision.txt").read_text().strip() == REVISION, "Actions revision")
    os.umask(0o077)
    out.mkdir()
    save_report(out/"revision.txt", REVISION+"\n")
    data = out/"data"
    data.mkdir()
    reader = inspector()
    mount(reader, HERE/"worker.py", "worker.py")
    mount(reader, HERE.parent/"whole/check.py", "whole.py")
    mount(reader, HERE.parents[1]/"tdpads/selection.py", "literal.py")
    mount(reader, HERE.parent/"pins_only/prepare.py", "prepare.py")
    mount(reader, carry/"join-1/model/expanded/device.toml", "original.toml")
    mount(reader, carry/"tieoffs-model-2/data/device.toml", "ties.toml")
    mount(reader, carry/"modes-model-1/data/extra.json", "extra.json")
    mount(reader, carry/"modes-taps-check-1/data/extra.json", "taps.json")
    mount(reader, carry/"whole-fields-1/extra.json", "enable.json")
    mount(reader, carry/"whole-switches-1/extra.json", "controls.json")
    mount(reader, carry/"modes-ingress-analysis-2/data/extra.json", "ingress.json")
    mount(reader, carry/"edge-fx-3/private/exits.json", "fx.json")
    mount(reader, carry/"transport-policies-2/fields.json", "unused.json")
    mount(reader, HERE/"boundary.py", "boundary.py")
    mount(reader, carry/"transport-inv-train-2/data/fields.json", "fixed.json")
    mount(reader, archive/"tdpads/activation-1/data/extra.json", "output.json")
    mount(reader, carry/"modes-arc-fields-1/data/switches.json", "terminal.json")
    mount(reader, carry/"modes-reset-2/data/switches.json", "reset.json")
    mount(reader, carry/"modes-enable-fields-2/data/sites.json", "extension.json")
    prep = reader.copy()
    mount(prep, carry/"union-prepare-4/data/device.toml", "union.toml")
    mount(prep, carry/"helper-three-1/data/device.toml", "helper.toml")
    mount(prep, archive/"tdpads/plan-2/data", "pads")
    made = run([*prep, "--bind", data, "/data", "/usr/bin/python3", "-SB", "/worker.py", "merge"],
               out/"merge.log")
    require(made.returncode == 0, "merge")
    save_report(out/"inventory.json", made.stdout)
    exe = kit/"xumi"
    tools = ["--ro-bind", exe, "/xumi", *libs([exe]), "--chdir", "/work"]
    compiled = run(["--bind", out, "/work", *tools, "--ro-bind", data/"device.toml", "/device/device.toml",
                    "/xumi", "device", "compile", "/device", "--out", "pack"], out/"compile.log")
    require(compiled.returncode == 0, "compile")
    faults = {"conflict": "E_IMPLEMENT", "pad_conflict": "E_DEVICE_DATA", "cut": "E_IMPLEMENT"}
    extra = dict.fromkeys(("conflict", "pad_conflict", "cut", "rst", "recover"), CASES["base"])
    for name, (key, init, clock, _) in (CASES | extra).items():
        dest = out/name
        dest.mkdir()
        part = (data/(name+".toml"), "/part/device.toml") if name in ("conflict", "pad_conflict") else (out/"pack", "/part")
        if name in ("cut", "rst"):
            clock = name
        result = run(["--bind", dest, "/work", *tools, "--ro-bind", *part,
                      "--ro-bind", HERE.parent/"pins_only/divider.xum", "/divider.xum",
                      "--ro-bind", data/(clock+".json"), "/pins.json", "/xumi", "implement", "/divider.xum",
                      "--pins", "/pins.json", "--device-data", "/part", "-P", f"KEY={key}", "-P", f"INIT={init}",
                      "--seed", "1", "--out", "delivery"], dest/"implement.log")
        if name in faults:
            require(result.returncode == 1 and result.stderr.startswith(faults[name])
                    and (name != "pad_conflict" or "conflicting writes" in result.stderr)
                    and not (dest/"delivery").exists(), "conflict")
        else:
            require(result.returncode == 0 and json.loads(result.stdout)["implementation"] == "native", name)
    for name in CASES:
        mount(reader, carry/"connected-7"/name/"delivery/image.bit", "before/"+name+".bit")
        mount(reader, carry/"connected-9"/name/"delivery", "enabled/"+name)
        mount(reader, carry/"connected-12"/name/"delivery", "ingress/"+name)
        mount(reader, carry/"connected-13"/name/"delivery", "boundary/"+name)
        mount(reader, carry/"connected-14"/name/"delivery", "terminal/"+name)
        mount(reader, carry/"connected-15"/name/"delivery", "reset/"+name)
        mount(reader, carry/"connected-11"/name/"delivery", "selector/"+name)
        mount(reader, carry/"connected-8"/name/"delivery/image.bit", "previous/"+name+".bit")
        mount(reader, carry/"join-td-1"/name/"td/design.bit", name+".bit")
        mount(reader, carry/"helper-candidate-1"/name/"delivery", "prior/"+name)
    mount(reader, out, "out")
    mount(reader, carry/"connected-7/data/device.toml", "before.toml")
    checked = run([*reader, "/usr/bin/python3", "-SB", "/worker.py", "audit"], out/"audit.log")
    require(checked.returncode == 0, "audit")
    save_report(out/"report.json", checked.stdout)


if __name__ == "__main__":
    main()
