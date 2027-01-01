"""Keep the physical names fixed while crossing a speed-grade boundary."""
from pathlib import Path
import shutil

from experiments.stage175.native.verify import require
from experiments.stage185.hardware.audit import LANES, audit
from .driver import Edit, run

SOURCE = Path(__file__).resolve().parents[2] / "stage185/hardware/lanes"


def replace(path, old, new):
    text = path.read_text()
    require(text.count(old) == 1, (path, old))
    path.write_text(text.replace(old, new))


def jobs():
    def item(name, period, profile, reason, device="base", **kw):
        return Edit(name, "lanes.xum", ("--opt", profile), reason,
                    device=device, period_ps=period, **kw)

    return [
        item("original", 1000, "area-3", "initial"),
        item("tight", 900, "area-3", "timing", checkpoint=True),
        item("slower", 900, "area-3", "device", "slow", resume="tight"),
        item("fast", 900, "timing-3", "opt", "slow"),
        item("impossible", 339, "timing-3", "", "slow", reject="no eligible candidate"),
        item("recovered", 900, "timing-3", "unchanged", "slow", checkpoint=True),
        item("original-grade", 900, "timing-3", "device", resume="recovered"),
        item("restored", 1000, "area-3", "timing"),
        *(item(opt, 1000, opt, "opt") for opt in LANES if opt != "area-3"),
        item("undo", 1000, "area-3", "opt"),
    ]


def stage(edit, folder, device):
    folder.mkdir()
    for name in ["pins.json", edit.top]:
        shutil.copyfile(SOURCE / name, folder / name)
    # The independent reader needs the actual grade, not the one in the
    # elementary example or the producer's internal loss estimates.
    shutil.copyfile(device / "device.toml", folder / "device.toml")
    replace(folder / edit.top, "period(1000ps)", f"period({edit.period_ps}ps)")


def exercise(exe, out):
    data = {"base": out / "base", "slow": out / "slow"}
    for folder in data.values():
        folder.mkdir()
        shutil.copyfile(SOURCE / "device.toml", folder / "device.toml")
    slower = data["slow"] / "device.toml"
    replace(slower, "q8 = [15, 780]", "q8 = [15, 810]")
    replace(slower, "delay_ps = 780", "delay_ps = 810")
    steps = jobs()
    folder = out / "lanes"
    results = run(exe, data, folder, steps, stage)
    anchors = dict(original=1, tight=8, slower=5, fast=4, recovered=4,
                   restored=1, undo=1)
    for edit, result in zip(steps, results["rows"], strict=True):
        if edit.reject:
            continue
        for arm in ("clean", "live"):
            row = folder / arm / edit.name
            checked = audit(row / "input", row / "chip", "lanes", edit.flags[-1],
                            "cli", edit.period_ps, 0)
            if edit.name in anchors:
                require(checked["drivers"]["q"] == anchors[edit.name], (edit.name, checked))
            result[arm] = checked
    return results
