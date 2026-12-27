"""Select Timing IR per mode and map the common implementation exactly once."""
import json
import shutil
from time import perf_counter_ns

from ...stage7d.measure import digest
from ...stage10 import FORMATS
from ...stage10.build import export, libraries, map_design, prepare
from ...stage10.constraints import ns
from . import HERE, LIMITS, TYP, require


def prepare_project(root, compiler, libs, output):
    work, target, inputs, base = prepare(root / "design", compiler)
    config = target.toolchain.config
    require(config["input_transition_ns"] == "0.1" and config["output_load_pf"] == "0.05",
            "expected the original driver and load")
    require(target.device.config["map_corner"] == TYP, "unexpected mapping corner")
    isolated = root / "peripheral"
    shutil.copytree(work, isolated)
    shutil.copyfile(HERE / "peripheral.xdlt", isolated / "peripheral.xdlt")
    io = export(isolated, compiler, inputs | {"timing": ["p10.xdlt", "peripheral.xdlt"]}, target, False)
    speed = json.loads((work / "tight.netmap").read_text())
    report = dict(project=inputs, driver=config, modes={})
    for mode, path, stem, snapshot in (("control", work, "base", base), ("speed", work, "tight", speed),
                                       ("peripheral", isolated, "base", io)):
        require(snapshot["definitions"] == base["definitions"], f"structure changed: {mode}")
        for fmt in FORMATS:
            require(digest(path / f"design.{fmt}") == digest(work / f"design.{fmt}"),
                    f"hardware changed: {mode} {fmt}")
        timing = snapshot["timing"]
        period, minimum = LIMITS[mode]
        require(ns(timing["clocks"][0]["period_ns"]) == str(period), "mode period mismatch")
        budget = {item["port"]: [ns(item[k+"_ns"]) for k in ("min", "max")]
                  for item in timing["io_budgets"]}
        expected = {"lhs": ["0.1", "0.2"], "rhs": ["0.1", "0.2"],
                    "sum": ["-0.2" if minimum == -200_000 else "-0.05", "0.15"]}
        require(budget == expected, f"wrong I/O mode: {budget}")
        sdc = work / f"{mode}.sdc"
        shutil.copyfile(path / f"{stem}.sdc", sdc)
        shutil.copyfile(sdc, output / sdc.name)
        report["modes"][mode] = dict(period_ns=period, budgets_ns=budget, sdc=digest(sdc),
                                     timing_files=snapshot["timing_files"],
                                     netmap=digest(path / f"{stem}.netmap"))
    original = libraries(libs, target.device.config)
    for lib in original.values():
        shutil.copyfile(lib, work / lib.name)
    views = libraries(work, target.device.config)
    report["liberty"] = {name: digest(lib) for name, lib in views.items()}
    mapped, costs = {}, {}
    for fmt in FORMATS:
        started = perf_counter_ns()
        mapped[fmt] = map_design(work, fmt, views[TYP], base, target.primitive.config)
        costs[fmt] = dict(mapping_and_icarus_ns=perf_counter_ns()-started, sta_ns={})
    return work, views, report, mapped, costs
