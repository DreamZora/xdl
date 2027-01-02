"""Paired, boardless CLI measurements; quality evidence precedes any speed claim."""
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import permutations
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import traceback

from experiments.evidence_output import new_report
from experiments.fabric import audit_timing
from experiments.stage181.check import timing_pins
from experiments.stage181.native import check
from experiments.stage186.benchmark.__main__ import measurement_prefix, run_cli
from experiments.stage186.benchmark.cases import inspect
from experiments.stage197.gatemate import output, save, timed
from experiments.stage197.reference import CASES, SEEDS, require, schedule
from experiments.stage197.summary import distribution
from .replay import decode

NATIVE = {
    "B": ("ccgm1a1-fbga324", "peppercorn-1.15-worst_spd-composite-1"),
    "P": ("ccgm1a1-fbga324-tree-sampled", "peppercorn-1.15-worst_spd-tree-sampled-2"),
}
COUNTER_ROLES = {
    "B": {"lut": 21, "dff": 4, "bridge": 4},
    "P": {"lut": 2, "table_tree:2,2": 4, "registered_table": 4, "bridge": 4},
}


def cases(cpus):
    orders = list(permutations("ARB"))
    for spec in schedule(cpus):
        rotation = spec["trial"] - 1 + (spec["window"] - 1) * 3
        order = list(orders[rotation % len(orders)])
        # Preserve the relative order of every original triplet.
        order.insert((spec["trial"] + 3 - spec["window"]) % 4, "P")
        for arm in order:
            yield spec | dict(arm=arm)


def vendor_commands(programs, spec):
    name = spec["design"]
    src = programs["inputs"] / name
    suite = programs["suite"] / spec["arm"] / "oss-cad-suite/bin"
    image = ["--image", f"DATA={src}/table.hex"] if name == "masked_bank" else []
    return {
        "export": [programs["xumi"], src / f"{name}.xum", "--emit", "v", "-o", "design.v",
                   *image, "--timing", src / f"{name}.xumt"],
        "synthesis": [suite / "yosys", "-ql", "synthesis.log", "-p",
                      f"read_verilog -sv design.v; synth_gatemate -top {name} -luttree -nomx8; "
                      "stat; write_json mapped.json"],
        "pnr_sta": [suite / "nextpnr-himbaechel", "-l", "route.log", "--device=CCGM1A1",
                    "--json", "mapped.json", "-o", f"ccf={src}/{name}.ccf", "-o", "out=impl.txt",
                    "--router", "router2", "--threads", "1", "--freq", "10", "--seed", str(spec["seed"]),
                    "--write", "routed.json", "--report", "timing.json", "--detailed-timing-report",
                    "--sdf", "route.sdf"],
        "image": [suite / "gmpack", "impl.txt", "image.bit"],
    }


def vendor_report(work, name):
    mapped = check.read(work / "mapped.json")["modules"][name]["cells"]
    routed = check.read(work / "routed.json")["modules"]["top"]
    settings = routed["settings"]
    require(settings["arch.type"] == "CCGM1A1" and all(int(settings[k], 2) == 1 for k in ("place", "route")),
            "wrong part or incomplete route")
    report = check.read(work / "timing.json")
    (clock, freq), = report["fmax"].items()
    require(freq["achieved"] >= freq["constraint"] == 10, freq)
    event = "posedge " + clock
    path, = [p for p in report["critical_paths"] if p["from"] == p["to"] == event]
    delay = sum(item["delay"] for item in path["path"])
    require(0 < delay <= 100 and abs(1000 / freq["achieved"] - delay) < .01, "invalid setup estimate")
    covered = timing_pins(routed, report, event, (work / "route.sdf").read_text())
    require(covered == CASES[name]["setup_endpoints"], ("endpoint count", covered))
    usage = Counter(c["type"] for c in mapped.values())
    require(usage["CC_BRAM_20K"] == CASES[name]["brams"], "RAM mapping")
    return dict(mapped=usage, placed=Counter(c["type"] for c in routed["cells"].values()),
                seed_state=settings["seed"], setup_endpoints=covered, timing=report["fmax"],
                critical_ns=delay, hold="not_checked", signoff=False)


def native_report(product, receipt, source, spec):
    report = inspect(product, receipt, source, spec["design"], spec["seed"])
    directory, revision = NATIVE[spec["arm"]]
    require(report["revision"] == revision, "wrong native package")
    (clock,) = report["constraints"]["clocks"]
    require(clock["frequency_hz"] == "10000000", clock)
    timing = report["timing_analysis"]
    paths = [p for p in timing["paths"] if p["class"] == "same_clock"]
    endpoints = {(p["to"], p["to_pin"]) for p in paths}
    require(len(endpoints) == CASES[spec["design"]]["flops"] and
            all(p["status"] == "estimated" and 0 < p["delay_ps"] <= 100_000
                and p["launch"] == p["capture"] == "clk"
                and p["launch_rising"] and p["capture_rising"] for p in paths), "native setup coverage")
    return dict(data=directory, revision=revision, mapping=report.get("mapping"),
                resources=report["resources"], timing=timing["coverage"],
                hold=timing["hold"], clock=clock, reference=timing["reference"],
                signoff=timing["signoff"], switches=report["switches"],
                critical_ps=max(p["delay_ps"] for p in paths), same_clock_endpoints=len(endpoints))


def probe(programs, work, spec, product):
    name = spec["design"]
    data = programs["data"] / NATIVE[spec["arm"]][0]
    args = [programs["probe"], programs["inputs"] / name, name, data, str(spec["seed"]), product]
    return subprocess.run(args, cwd=work, capture_output=True, timeout=240)


def run_one(programs, work, row):
    spec = row["case"]
    name, arm = spec["design"], spec["arm"]
    source = programs["inputs"] / name
    pins = source / "pins.json"
    row["stage"] = "delivery"
    if arm in NATIVE:
        data = programs["data"] / NATIVE[arm][0]
        product = work / "design"
        row["design"] = [f"{name}.toml"]
        start = perf_counter_ns()
        receipt = run_cli(programs["prefix"], source, data, work, row)
    else:
        product = work
        row["steps"] = {}
        recipe = vendor_commands(programs, spec)
        path = os.environ["PATH"]
        try:
            os.environ["PATH"] = f"{recipe['synthesis'][0].parent}:/usr/bin:/bin"
            start = perf_counter_ns()
            for key, args in recipe.items():
                step = timed(work, key, list(map(str, args)), start)
                row["steps"][key] = step
                require(step["exit_code"] == 0 and not step["timeout"], (key, step))
        finally:
            os.environ["PATH"] = path
        row["wall_ns"] = step["start_ns"] + step["wall_ns"]
        row["cpu_ns"] = sum(s["cpu_ns"] for s in row["steps"].values())
        row["peak_kib"] = max(s["peak_kib"] for s in row["steps"].values())
        row["resource_source"] = "wait4"
        row["rtl_to_image_ns"] = row["wall_ns"] - row["steps"]["synthesis"]["start_ns"]

    image = product / "image.bit"
    row["image_bytes"] = image.stat().st_size
    require(row["image_bytes"] > 0, "empty image")
    row["stage"] = "independent_readback"
    started = perf_counter_ns()
    try:
        row["recovery"] = decode(image, pins, name, work / "decoded")
    except Exception as exc:
        row["recovery_error"] = repr(exc)
        (work / "decode-error.log").write_text(traceback.format_exc())
    row["decode_ns"] = perf_counter_ns() - started
    if "recovery" in row:
        row["through_replay_ns"] = perf_counter_ns() - start
    row["stage"] = "quality"
    if arm in NATIVE:
        row["native"] = native_report(product, receipt, source, spec)
        row["stage"] = "separate_probe"
        result = probe(programs, work, spec, product)
        require(result.returncode == 0, result.stderr[-1500:].decode(errors="replace"))
        row["probe"] = json.loads(result.stdout)
        if arm == "P":
            row["selection"] = row["probe"].pop("selection")
        require(all(type(n) is int and n > 0 for n in row["probe"].values()), "probe duration")
    else:
        row["vendor"] = vendor_report(work, name)
    row["stage"] = "independent_readback"
    require("recovery" in row, row.get("recovery_error"))
    if arm in NATIVE and name == "pulse_count":
        # The 187 counter driver also consumes this module's negative controls.
        from experiments.stage187.gm.counter import positions

        cells = positions(work / "decoded/decoded.txt", pins)
        row["native"]["roles"] = Counter(c["role"] for c in cells)
    row["stage"] = "verified"
    row["status"] = "ok"


def validate(cpus, programs, rows):
    expected = list(cases(cpus))
    require(len(rows) == len(expected), "missing row")
    groups = defaultdict(dict)
    for spec, row in zip(expected, rows, strict=True):
        require(row["case"] == spec and row["status"] == "ok", "failed trial")
        require(row["recovery"]["routing"] == "independent"
                and row["recovery"]["result"] == f"PASS samples={CASES[spec['design']]['samples']}",
                "missing independent replay")
        require(all(row[k] > 0 for k in ("image_bytes", "wall_ns", "cpu_ns", "peak_kib", "decode_ns")),
                "invalid delivery")
        require(row["through_replay_ns"] >= row["wall_ns"] + row["decode_ns"], "truncated replay")
        arm = spec["arm"]
        groups[spec["design"], spec["window"], spec["trial"]][arm] = row
        if arm in NATIVE:
            native = row["native"]
            require((native["data"], native["revision"]) == NATIVE[arm], "wrong native package")
            if spec["design"] == "pulse_count":
                require(native["roles"] == COUNTER_ROLES[arm]
                        and sum(native["roles"].values()) == row["recovery"]["cpe_slots"], "counter occupancy")
            else:
                observed = row["recovery"]
                require(observed["cpe_slots"] == {"B": 77, "P": 65}[arm] and observed["pins"] == 55
                        and observed["counts"]["ff"] == 11 and observed["counts"]["ram"] == 1
                        and native["same_clock_endpoints"] == 11, "RAM occupancy")
            if arm == "P":
                selection = row["selection"]
                require(selection["mapping"] and selection["mapping"] == native["mapping"]
                        and selection["selection_encode_ns"] > 0, "wrong chosen cover")
        else:
            expected_steps = vendor_commands(programs, spec)
            require(list(row["steps"]) == list(expected_steps), "stage set")
            for name, args in expected_steps.items():
                step = row["steps"][name]
                require(step["argv"] == list(map(str, args)) and step["exit_code"] == 0
                        and step["timeout"] is False and step["wall_ns"] > 0, "wrong tool or arguments")
    for pair in groups.values():
        slots = {arm: row["recovery"]["cpe_slots"] for arm, row in pair.items()}
        require(slots["P"] <= min(slots["A"], slots["R"]), ("CPE budget", slots))
        require(pair["P"]["native"]["critical_ps"] < pair["B"]["native"]["critical_ps"],
                "packed path did not improve")


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        spec = row["case"]
        groups[spec["window"], spec["design"], spec["arm"]].append(row)
    result = []
    for (window, design, arm), trials in groups.items():
        group = dict(window=window, design=design, arm=arm, attempts=len(trials),
                     verified=sum(t["status"] == "ok" for t in trials))
        if all(t["status"] == "ok" for t in trials):
            group["cpe_slots"] = distribution(t["recovery"]["cpe_slots"] for t in trials)
            group["critical_ns"] = distribution(
                t["native"]["critical_ps"] / 1000 if arm in NATIVE else t["vendor"]["critical_ns"]
                for t in trials)
            group["delivery"] = {k: distribution(t[k] for t in trials)
                                 for k in ("wall_ns", "cpu_ns", "peak_kib", "decode_ns", "through_replay_ns", "image_bytes")}
            if arm in NATIVE:
                group["separate_probe"] = {k: distribution(t["probe"][k] for t in trials)
                                           for k in trials[0]["probe"]}
                if arm == "P":
                    group["selection_encode_ns"] = distribution(t["selection"]["selection_encode_ns"]
                                                                 for t in trials)
            else:
                group["tool_wall_ns"] = {k: distribution(t["steps"][k]["wall_ns"] for t in trials)
                                         for k in trials[0]["steps"]}
        result.append(group)
    return dict(groups=result, verdict="not_comparable",
                gaps=["no_hold_or_external_io_signoff", "native_ideal_clock", "no_nine_profile_calibration",
                      "separate_native_phase_probe", "seven_pairs_per_window"])


def negative(out, images, pins):
    bad = check.read(pins)
    pads = bad["pins"]
    pads["q[0]"], pads["q[1]"] = pads["q[1]"], pads["q[0]"]
    save(out / "swap.json", bad)
    faults = {}
    for arm, image in images.items():
        swapped = decode(image, out / "swap.json", "pulse_count", out / f"swap-{arm}", reject="after 1:")
        recovered = decode(image, pins, "pulse_count", out / f"restored-{arm}")
        damaged = bytearray(image.read_bytes())
        damaged[4] ^= 1
        corrupt = out / f"damaged-{arm}.bit"
        corrupt.write_bytes(damaged)
        tool = Path(os.environ["XUMI_GM_ROOT"]) / "bin/gmunpack"
        refused = check.reference([tool, corrupt, f"bad-{arm}.txt"], out, fail=True)
        require("CRC" in refused.upper(), "CRC error not reported")
        faults[arm] = dict(swapped=swapped["result"], recovery=recovered["result"], crc="rejected")
    return faults


def reject_records(cpus, programs, rows, out):
    detected = []
    def packed_trial(design):
        return next(i for i, row in enumerate(rows)
                    if row["case"]["arm"] == "P" and row["case"]["design"] == design)
    packed = packed_trial("pulse_count")
    bank = packed_trial("masked_bank")
    for reason, mutate in (
        ("missing row", lambda r: r.pop()),
        ("failed trial", lambda r: r[0].update(status="failed")),
        ("missing independent replay", lambda r: r[0]["recovery"].update(routing="borrowed")),
        ("wrong tool or arguments", lambda r: r[0]["steps"]["pnr_sta"]["argv"].append("--no-tmdriv")),
        ("wrong native package", lambda r: r[packed]["native"].update(revision=NATIVE["B"][1])),
        ("counter occupancy", lambda r: r[packed]["recovery"].update(cpe_slots=13)),
        ("RAM occupancy", lambda r: r[bank]["recovery"].update(cpe_slots=64)),
        ("wrong chosen cover", lambda r: r[packed]["native"].update(mapping="wrong")),
    ):
        bad = deepcopy(rows)
        mutate(bad)
        try:
            validate(cpus, programs, bad)
        except ValueError as error:
            require(str(error) == reason, f"incorrect rejection: {error}")
            detected.append(reason)
        else:
            raise AssertionError(f"accepted {reason}")
    # An altered receipt must also be caught by the actual Rust recomputation,
    # not just by the sample ledger. Never edit the recorded CLI output.
    spec = rows[packed]["case"]
    original = out / f"pulse_count-{spec['seed']}-P/design"
    with TemporaryDirectory(dir=programs["suite"]) as tmp:
        work = Path(tmp)
        clone = shutil.copytree(original, work / "design", ignore=shutil.ignore_patterns("report.json"))
        report = check.read(original / "report.json")
        save(clone / "report.json", report | {"mapping": "wrong"})
        result = probe(programs, work, spec, clone)
        require(result.returncode != 0 and b"probe and CLI mapping differ" in result.stderr,
                ("mapping fault", result.stderr[-1000:]))
        detected.append(result.stderr.decode().strip())
    return detected


def audit_counters(out, data):
    """After timing, reconcile decoded sites, routes and setup with both native packages."""
    from experiments.stage187.gm import counter, sampled_timing

    pins = out / "inputs/pulse_count/pins.json"
    products = {(arm, seed): out / f"pulse_count-{seed}-{arm}" / "design"
                for arm in NATIVE for seed in SEEDS}
    layouts = {k: check.read(folder / "layout.json") for k, folder in products.items()}
    results = {}
    for arm, (directory, revision) in NATIVE.items():
        part = data / directory
        device = check.read(part / "device.json")
        require(device["revision"] == revision, "unexpected counter data")
        lib = device["timing"]["cells"]
        audit_timing.check_library(device["part"], lib)
        if arm == "P":
            save(out / "sampled-timing.json", sampled_timing.verify(lib["registered_table"]))
        edges = audit_timing.selected_switches(part / "switches.bin",
                                              [layouts[arm, seed] for seed in SEEDS], device)
        for seed in SEEDS:
            folder = products[arm, seed]
            cells = counter.positions(folder.parent / "decoded/decoded.txt", pins)
            graph = counter.audit(part, folder, check.read(folder / "report.json"), cells, full_tree=False)
            timing = audit_timing.audit(folder, "pulse_count", seed, device, layouts[arm, seed], edges)
            require(timing["same_clock_estimated"] == 4 and not timing["same_clock_missing"]
                    and not timing["same_clock_negative_slack"], "incomplete setup audit")
            results[f"{arm}-{seed}"] = dict(cells=cells, graph=graph, timing=timing)
        del device, edges
    save(out / "counter-audit.json", results)


def audit_banks(out, data):
    """Check the decoded structures of the same images used in the timed trials."""
    from . import ram
    pins = out / "inputs/masked_bank/pins.json"
    swapped = check.read(pins)
    ports = swapped["pins"]
    ports["mask[0]"], ports["mask[1]"] = ports["mask[1]"], ports["mask[0]"]
    save(out / "swap-mask.json", swapped)
    results = {}
    for arm, (directory, _) in NATIVE.items():
        part = data / directory
        kind = ram.OLD if arm == "B" else ram.HIGH
        device = check.read(part / "device.json")
        ram.ram_contract(device, kind)
        layouts = {seed: check.read(out / f"masked_bank-{seed}-{arm}/design/layout.json") for seed in SEEDS}
        edges = audit_timing.selected_switches(part / "switches.bin", layouts.values(), device)
        for seed, layout in layouts.items():
            key = f"masked_bank-{seed}-{arm}"
            folder = out / key
            chip = folder / "design"
            obs = ram.recover(folder, pins, kind, False)
            report = check.read(chip / "report.json")
            proof = audit_timing.audit(chip, "masked_bank", seed, device, layout, edges)
            require(proof["same_clock_estimated"] == 11 and not proof["same_clock_missing"]
                    and not proof["same_clock_negative_slack"], "incomplete RAM setup audit")
            graph = ram.audit(part, chip, report, [*obs["halves"], obs["ram"]], full_tree=False)
            results[key] = dict(graph=graph, timing=proof, **obs)
        del device, edges
    image = out / "masked_bank-1-P/design/image.bit"
    wrong = decode(image, out / "swap-mask.json", "masked_bank", out / "wrong-mask",
                   reject="RAM write mask at 2050")
    restored = decode(image, pins, "masked_bank", out / "restore-mask")
    save(out / "bank-audit.json", dict(cases=results, rejected=wrong["result"], restored=restored["result"]))


def main():
    xumi, data, suite, out = map(Path, sys.argv[1:])
    cpus = sorted(os.sched_getaffinity(0))
    revision = output("git", "rev-parse", "HEAD")
    require(revision == os.environ["GITHUB_SHA"], "revision mismatch")
    save(out / "environment.json", dict(revision=revision, run=os.environ["GITHUB_RUN_ID"],
         host=platform.platform(), cpus=cpus, xumi=output(xumi, "--version"),
         suite=(out / "A.versions").read_text(), source=(data / "SOURCES").read_text(),
         release=(out / "release.txt").read_text(), board="not_run"))
    inputs = out / "inputs"
    inputs.mkdir()
    for name in CASES:
        src = inputs / name
        src.mkdir()
        check.fixture(name, src)
        shutil.copyfile(check.HERE.parent / f"{name}.ccf", src / f"{name}.ccf")
    programs = dict(xumi=xumi, prefix=measurement_prefix(xumi), data=data,
                    suite=suite, inputs=inputs, probe=suite / "build/target/release/examples/gm_quality")
    rows, images, saved = [], {}, {}
    try:
        with new_report(out / "samples.jsonl").open("x") as log:
            for spec in cases(cpus):
                os.sched_setaffinity(0, {spec["cpu"]})
                name, arm, seed = spec["design"], spec["arm"], spec["seed"]
                row = dict(case=spec, seed=seed, status="failed")
                with TemporaryDirectory(dir=suite) as tmp:
                    work = Path(tmp)
                    tag = (name, seed, arm)
                    try:
                        run_one(programs, work, row)
                        image = work / ("design/image.bit" if arm in NATIVE else "image.bit")
                        if tag in saved:
                            require(image.read_bytes() == saved[tag].read_bytes(), "non-reproducible image")
                        else:
                            dest = out / f"{name}-{seed}-{arm}"
                            shutil.copytree(work, dest, ignore=shutil.ignore_patterns("*.vvp"))
                            saved[tag] = dest / image.relative_to(work)
                        if name == "pulse_count" and seed == 1:
                            images[arm] = saved[tag]
                    except Exception as exc:
                        row.update(status="failed", error=repr(exc))
                        failure = out / f"failed-{name}-{arm}-{seed}"
                        if not failure.exists():
                            shutil.copytree(work, failure, ignore=shutil.ignore_patterns("*.vvp"))
                            (failure / "error.log").write_text(traceback.format_exc())
                print(json.dumps(row, allow_nan=False), file=log, flush=True)
                print(spec, row["status"], row.get("error", ""), flush=True)
                rows.append(row)
    finally:
        os.sched_setaffinity(0, cpus)
    save(out / "summary.json", summarize(rows))
    save(out / "faults.json", negative(out, images, inputs / "pulse_count/pins.json"))
    validate(cpus, programs, rows)
    require(set(images) == set("ARBP"), "missing fault samples")
    save(out / "rejected.json", reject_records(cpus, programs, rows, out))
    audit_counters(out, data)
    audit_banks(out, data)


if __name__ == "__main__":
    main()
