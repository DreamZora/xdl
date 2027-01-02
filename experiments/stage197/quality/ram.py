"""Paired hardware-only GateMate RAM trial, independent of the 98 delivery measurements."""
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.evidence_output import save_report
from experiments.fabric import audit_timing as timing
from experiments.stage133bind.sandbox import isolate
from experiments.stage181.native import check
from experiments.stage181.native.connect import Replay
from experiments.stage181.native.cpe import _halves, _uses
from experiments.stage187.gm import sampled_timing
from experiments.stage187.gm.check import TREE, audit
from experiments.stage197.reference import SEEDS, require
from .__main__ import NATIVE
from .replay import decode

NAME = "masked_bank"
LIMIT = {1: 77, 7: 71, 41: 70}
OLD = timing.HOLD
HIGH = timing.HOLD_HIGH
TREE_PACK = ("ccgm1a1-fbga324-tree", "peppercorn-1.15-worst_spd-tree-2")
RAM_INPUTS = {"EN", "WE", *(f"A{i}" for i in range(11)),
              *(f"{role}{i}" for role in ("D", "M") for i in range(10))}
RAM_OUTPUTS = {f"Q{i}" for i in range(10)}


def ram_contract(device, kind):
    """Ignore only the signature itself; every site and arc must survive migration."""
    banks = [site for site in device["sites"] if site["kind"].startswith("ram_")]
    require(len(banks) == 32, "RAM inventory")
    for site in banks:
        require(site["kind"] == kind and site["pins"].keys() == RAM_INPUTS | RAM_OUTPUTS | {"CLK"}
                and len(site["params"]) == 20480, site["name"])
    return [site | {"kind": OLD} for site in banks], device["timing"]["cells"][kind]


def reject_old(xumi, current, part, src, out):
    """Reintroduce just the bad signature, not an alleged historical package."""
    device = check.read(current / "device.json")
    require(device["revision"] == NATIVE["P"][1] and device["schema"] == 2, "wrong input package")
    for site in device["sites"]:
        if site["kind"] == HIGH:
            site["kind"] = OLD
    library = device["timing"]["cells"]
    library[OLD] = library.pop(HIGH)
    device["revision"] = "test-missing-polarities"
    with (part / "device.json").open("x") as f:
        json.dump(device, f, separators=(",", ":"))
        f.write("\n")
    shutil.copyfile(current / "switches.bin", part / "switches.bin")
    with TemporaryDirectory() as work:
        cmd = [*isolate(xumi, work), "--ro-bind", part, "/part", "/xumi", "device", "check", "/part"]
        result = subprocess.run(cmd, check=True, capture_output=True, timeout=60)
    receipt = json.loads(result.stdout)
    require(receipt["status"] == "ok" and receipt["revision"] == device["revision"], "faulty data")
    error = check.implement(xumi, part, src / "pins.json", src / (NAME+".toml"), 1,
                            out / "invalid", reject=True)
    require("E_IMPLEMENT" in error and "cells (2048x10)" in error
            and "no matching memory geometry, read_old behavior and write mask" in error, error)
    check.save(out / "missing-polarity.json", dict(device=receipt, implementation=error))


def recover(folder, pins, kind, edited):
    """Reconstruct CPE halves and RAM anchor without looking at the selected sites."""
    view = Replay((folder / "decoded/decoded.txt").read_text(), check.signature(pins))
    locations = []
    for x, y, half, _, fields, tables, registered in _halves(view.tiles):
        left, right, root = tables
        if half == 1:
            require(fields.get("INIT_L20") == 12, ("lower bypass", x, y))
        if fields.get(f"C_RAM_O{half}"):
            require(not registered, ("bridge drives a register", x, y))
            role = "bridge"
        elif registered:
            require((right, root) == (0, 10) and fields["C_CPE_CLK"] == 2, ("sample input", x, y))
            role = "dff" if left == 10 else "registered_table"
        elif _uses(root, 0) and _uses(root, 1):
            role = TREE
        else:
            require((right, root) == (0, 10), ("unexpected simple LUT", x, y))
            role = "lut"
        locations.append(dict(role=role, x=x, y=y, half=half, tables=tables))

    # Two active bridge halves on one CPE use one slot, not two.
    by_role = Counter(c["role"] for c in locations)
    require(by_role["dff"] + by_role["registered_table"] == 11, by_role)
    slots = {(c["x"], c["y"]) for c in locations}
    bridges = {(c["x"], c["y"]) for c in locations if c["role"] == "bridge"}
    require(len(bridges) == 40 and len(slots) == len(locations) - by_role["bridge"] + 40,
            ("CPE overlap", by_role))
    (col, row), = view.rams
    require(view.rams[col, row]["RAM_cfg_input_config_a0"] == 4, "expected active A0")
    data = view.init[col, row]
    for index in range(2048):
        start = 10 * (index // 4)
        group = int.from_bytes(data[start:start+5], "little")
        expected = ((index * 137 + 23) & 1023) ^ int(edited and index == 0)
        require(group >> (10 * (index % 4)) & 1023 == expected, ("RAM initializer", index))
    ram = dict(role=kind, x=33 + col * 32, y=1 + row * 16, words=2048)
    return dict(roles=by_role, slots=len(slots), bridge_slots=len(bridges),
                ram=ram, halves=locations)


def deliver(xumi, part, src, seed, folder, kind, revision, *, edited=False):
    print("Implement and recover", folder.name, flush=True)
    pins = src / "pins.json"
    report = check.implement(xumi, part, pins, src / (NAME+".toml"), seed, folder)
    require(report["revision"] == revision, "incorrect device revision")
    replay = decode(folder / "image.bit", pins, NAME, folder / "decoded",
                    sources=src if edited else check.HERE.parent)
    obs = recover(folder, pins, kind, edited)
    require(replay["pins"] == 55 and replay["routing"] == "independent"
            and replay["cpe_slots"] == obs["slots"], replay)
    graph = audit(part, folder, report, [*obs["halves"], obs["ram"]], full_tree=False)
    result = dict(seed=seed, revision=revision, mapping=report.get("mapping"),
                  image_bytes=report["image_bytes"], replay=replay, graph=graph, **obs)
    check.save(folder / "recovery.json", result)
    return result


def timing_checks(part, kind, out, records):
    device = check.read(part / "device.json")
    library = device["timing"]["cells"]
    timing.check_library(device["part"], library)
    require(library[kind]["setup"].keys() == RAM_INPUTS and
            library[kind]["tcq"].keys() == RAM_OUTPUTS, "memory setup/tcq")
    if "registered_table" in library:
        check.save(out / "sampled-timing.json", sampled_timing.verify(library["registered_table"]))
    layouts = {key: check.read(out / key / "layout.json") for key in records}
    edges = timing.selected_switches(part / "switches.bin", layouts.values(), device)
    for tag, layout in layouts.items():
        folder = out / tag
        proof = timing.audit(folder, NAME, records[tag]["seed"], device, layout, edges)
        cells = check.read(folder / "circuit.json")["cells"]
        paths = check.read(folder / "report.json")["timing_analysis"]["paths"]
        captures = {cells[p["to"]]["name"] for p in paths if p["class"] == "same_clock"}
        require(captures == {"cells$valid", *(f"delayed[{i}]" for i in range(10))}
                and not proof["same_clock_missing"] and not proof["same_clock_negative_slack"], proof)
        require({p["to_pin"] for p in paths if cells[p["to"]]["kind"] == kind} == RAM_INPUTS | {"CLK"},
                "missing RAM endpoint")
        records[tag]["timing"] = proof
    return ram_contract(device, kind)


def fault_checks(out, src):
    pins = src / "pins.json"
    swapped = check.read(pins)
    p = swapped["pins"]
    p["mask[0]"], p["mask[1]"] = p["mask[1]"], p["mask[0]"]
    other = out / "swap.json"
    check.save(other, swapped)
    errors = {}
    for tag in ("B-1", "P2-1"):
        image = out / tag / "image.bit"
        mismatch = decode(image, other, NAME, out / ("swap-"+tag), reject="RAM write mask at 2050")
        raw = bytearray(image.read_bytes())
        raw[4] ^= 1
        bad = out / f"damaged-{tag}.bit"
        with bad.open("xb") as stream:
            stream.write(raw)
        tool = Path(os.environ["XUMI_GM_ROOT"]) / "bin/gmunpack"
        refused = check.reference([tool, bad, f"invalid-{tag}.txt"], out, fail=True)
        require("CRC" in refused.upper(), "damaged frame")
        restored = decode(image, pins, NAME, out / ("restored-"+tag))
        errors[tag] = dict(mask=mismatch["result"], crc=refused.strip(), restored=restored["result"])
    mismatch = decode(out / "edit/image.bit", pins, NAME, out / "wrong-init",
                      reject="RAM word or missing clock at 0")
    errors["initial_value"] = mismatch["result"]
    require((out / "rollback/image.bit").read_bytes() == (out / "P2-1/image.bit").read_bytes(),
            "rollback did not reproduce P2")
    check.save(out / "faults.json", errors)


def run(xumi, root, out):
    out.mkdir()
    src = out / "input"
    src.mkdir()
    check.fixture(NAME, src)
    with TemporaryDirectory() as tmp:
        reject_old(xumi, root / NATIVE["P"][0], Path(tmp), src, out)
    altered = out / "changed"
    altered.mkdir()
    check.fixture(NAME, altered)
    program = altered / "table.hex"
    words = program.read_text()
    require(words.startswith("017\n"), "unexpected first word")
    program.write_text("016\n" + words[4:])
    bench = check.HERE.parent / "masked_bank_tb.v"
    oracle = bench.read_text()
    require(oracle.count("i * 137 + 23;") == 1, "oracle drift")
    save_report(altered / bench.name,
                oracle.replace("i * 137 + 23;", "(i * 137 + 23) ^ (i == 0);"))
    cases = {}
    base = None
    for arm, pack in (("B", NATIVE["B"]), ("tree", TREE_PACK), ("P2", NATIVE["P"])):
        part, revision = root / pack[0], pack[1]
        kind = OLD if arm == "B" else HIGH
        seeds = (1,) if arm == "tree" else SEEDS
        batch = {f"{arm}-{seed}": (src, seed) for seed in seeds}
        if arm == "P2":
            batch.update(edit=(altered, 1), rollback=(src, 1))
        records = {tag: deliver(xumi, part, source, seed, out / tag, kind, revision, edited=tag == "edit")
                   for tag, (source, seed) in batch.items()}
        contract = timing_checks(part, kind, out, records)
        if arm == "B":
            base = contract
        else:
            require(contract == base, ("RAM sites or timing changed", arm))
        cases.update(records)
    fault_checks(out, src)
    check.save(out / "summary.json", dict(revision=os.environ["GITHUB_SHA"], cases=cases,
                                          board="not_run", signoff="not_verified", suite_limits=LIMIT))
    for seed in SEEDS:
        b = cases[f"B-{seed}"]
        p = cases[f"P2-{seed}"]
        require(b["slots"] == 77 and p["roles"]["registered_table"] > 0
                and p["slots"] < b["slots"] and p["slots"] <= LIMIT[seed],
                ("slot threshold", seed, b["slots"], p["slots"]))


if __name__ == "__main__":
    run(*(Path(arg).resolve() for arg in sys.argv[1:]))
