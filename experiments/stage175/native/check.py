"""Produce and independently replay native iCE40 images in GitHub Actions."""
from argparse import ArgumentParser
from dataclasses import dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
import traceback

from experiments.evidence_output import new_report, save_report
from .run import implement
from .verify import CHIPDB, command, decode, require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SEEDS = (1, 7, 41)
PACKAGES = {"hx1k": "tq144", "hx8k": "ct256", "up5k": "sg48"}
# Each six-pin counter uses ordinary inputs/outputs and a dedicated clock pad.
PADS = {
    "hx1k": ("21", "112", "113", "74", "75", "76"),
    "hx8k": ("J3", "A1", "A5", "C9", "C11", "C13"),
    "up5k": ("20", "2", "3", "25", "26", "27"),
}


def write(path, value):
    save_report(new_report(path), json.dumps(value, indent=2) + "\n")


@dataclass
class Case:
    filename: str
    args: tuple
    module: str
    bench: Path
    outputs: set
    samples: int
    memory: str = ""
    multiply: bool = False


def fixture(folder, part, mode):
    if mode == "counter":
        shutil.copyfile(HERE / "counter.xum", folder / "counter.xum")
        pins = dict(zip(("clk", "rst", "enable", "q[0]", "q[1]", "q[2]"), PADS[part], strict=True))
        return pins, Case("counter.xum", (), "counter", HERE / "counter_tb.v", {"q"}, 95)
    pcf = ROOT / "extensions/ice40/boardless" / part / "pins.pcf"
    pins = dict(re.findall(r"^set_io (\S+) (\S+)$", pcf.read_text(), re.M))
    require(len(pins) == {"hx1k": 84, "hx8k": 50, "up5k": 31}[part], (part, len(pins)))
    if part == "hx8k":
        for name in ("TraceTop.xum", "TraceLane.xum", "xumi.toml", "board.xumt",
                     "right.xumt", "shared.jsonl", "split.jsonl"):
            shutil.copyfile(ROOT / "examples/mapping" / name, folder / name)
        return pins, Case("xumi.toml", ("--config", "split"), "TraceTop", HERE.parent / "lanes_tb.v",
                          {"a", "b", "copy_a", "copy_b"}, 1043)
    args = ("--image", "DATA=data.hex")
    shutil.copyfile(ROOT / "experiments/stage36a/data.hex", folder / "data.hex")
    if part == "hx1k":
        shutil.copyfile(ROOT / "experiments/stage39b/Manual.xum", folder / "ram.xum")
        return pins, Case("ram.xum", args, "Ram", HERE.parent / "ram_tb.v", {"q", "delayed"}, 3079,
                          "RAM edges=1540 writes=736 bits=5952 reads=1280 holds=257 falling=1540 reset_after_accept=736 paused=1")
    shutil.copyfile(ROOT / "experiments/stage154/lookup.xum", folder / "lookup.xum")
    return pins, Case("lookup.xum", args, "lookup", HERE.parent / "lookup_tb.v", {"product", "seen"}, 2399,
                      "RAM edges=800 writes=121 bits=1936 reads=756 holds=42 falling=800 reset_after_accept=121 paused=1", True)


def replay(folder, case, record, *, rejection=None):
    args = ["-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS", "-s", "bench", "-o", "playback.vvp",
            "chip.v", "cells_sim.v", "bench.v"]
    bench = case.bench.read_text()
    if case.module == "Ram":
        # The old socket finishes exactly on the final negative edge.
        # Keep the original 40 ns cadence except one high pause. Don't
        # replace inputs or exit before storage has settled after the write.
        end = "#10 clk = 0;"
        before = "#10;\n            if (cycle > 1)"
        require(bench.count(end) == bench.count(before) == 1, "missing clock phase")
        bench = bench.replace(end, "if (cycle == 259) #80; " + end + " #2;")
        bench = bench.replace(before, "#8;\n            if (cycle > 1)")
    if case.multiply:
        end = "{clk,probe}=2'b00;"
        require(bench.count(end) == 1, "missing clock phase")
        bench = bench.replace(end, "if (i == 288) #80; " + end)
    save_report(new_report(folder / "bench.v"), bench)
    lines = []
    if case.memory:
        row = re.fullmatch(r"X(\d+)Y(\d+)/ram", record["ram"])
        scope = f"bench.dut.pads.ram40_{row[1]}_{row[2]}"
        source = (HERE / "ram_probe.v").read_text().replace("__RAM__", scope)
        save_report(new_report(folder / "ram_probe.v"), source)
        args.extend(["-s", "ram_probe", "ram_probe.v"])
        lines.append(case.memory)
    if case.multiply:
        args.insert(1, "-DLOOKUP")
    lines.append(f"PASS samples={case.samples}" + (" writes=121" if case.multiply else ""))
    command(folder, "iverilog", *args)
    simulation = (folder / "playback.vvp").read_text()
    for model, required in (("SB_RAM40_4KNW", bool(case.memory)), ("SB_RAM40_4K", bool(case.memory)),
                            ("SB_MAC16", case.multiply)):
        count = len(re.findall(rf'\.scope module, "[^"]+" "{model}"', simulation))
        require(count == int(required), ("missing or extra model", model, count))
    text = command(folder, "vvp", "-N", "playback.vvp", fail=rejection is not None)
    save_report(new_report(folder / "trace.log"), text)
    if rejection:
        require(rejection in text and "PASS" not in text, (rejection, text))
        return dict(rejected=text.splitlines()[0])
    require(text.splitlines() == lines, ("incomplete pin or memory trace", lines, text[:300]))
    return dict(status="checked", pin_samples=case.samples, measured=lines)


def inspect(folder, case, part, pins, *, rejection=None):
    work = folder / "reference"
    work.mkdir()
    report = decode(work, folder / "native/image.bit", part, PACKAGES[part], pins,
                    case.module, case.outputs, ram=bool(case.memory), dsp=case.multiply)
    clocks = sorted(pins[name] for name in ("clk", "probe") if name in pins)
    require(report["clock_pads"] == clocks, ("wrong clock pad", clocks, report))
    if case.module == "counter":
        require(len(report["dff"]) == 3, ("expected a three-bit register", report))
    report["behavior"] = replay(work, case, report, rejection=rejection)
    write(work / "decoded.json", report)
    return report


def faults(folder, case, part, pins, produce, data):
    good = folder / "41/native/image.bit"
    rejected = {}
    if case.memory:
        from .ram import reject_same_edge
        rejected["same_edge_ram"] = reject_same_edge(folder / "41/reference", part)
    if case.multiply:
        from .dsp import reject_fault
        work = folder / "41/reference"
        fault = reject_fault(work / "recovered.asc", (work / "raw.v").read_text(), CHIPDB / "chipdb-5k.txt")
        return dict(rejected, changed_dsp_mode=fault, recovered=replay_after_mode_fault(folder, case, part, pins))
    if case.module == "counter":
        from .layout import reject_bindings
        rejected["bindings"] = reject_bindings(data, folder / "41/native", part, PACKAGES[part], pins, 41)
        # An actual corrupt bit must fail the independent unpacker's CRC check.
        corrupt = folder / "corrupt"
        corrupt.mkdir()
        payload = bytearray(good.read_bytes())
        payload[100] ^= 1
        (corrupt / "bad.bit").write_bytes(payload)
        command(corrupt, "iceunpack", "bad.bit", "bad.asc", fail=True)
        error = (corrupt / "reference.log").read_text()
        require("CRC Check FAILED" in error, error)
        rejected["corrupt_image"] = "CRC"
        wrong = produce("wrong-package", 41, package="wrong", reject=True)
        require("package" in wrong.lower() or "target" in wrong.lower(), wrong)
        rejected["wrong_package"] = wrong
        name, expected = "step", "tick=1 clk=1 expected=001 actual=011"
        changed = dict(pins)
        changed["q[0]"], changed["q[1]"] = pins["q[1]"], pins["q[0]"]
        swapped = produce("pins", 41, pads=changed)
        require(good.read_bytes() != (swapped / "native/image.bit").read_bytes(), "unchanged output assignment")
        rejected["pins"] = inspect(swapped, case, part, pins,
                                   rejection="tick=1 clk=1 expected=001 actual=010")["behavior"]
        rejected["mixed_image"] = mixed_image(data, folder, part, pins, swapped)
        moved = dict(pins, clk={"hx1k": "20", "hx8k": "C8", "up5k": "23"}[part])
        clock = produce("clock", 41, pads=moved)
        require(good.read_bytes() != (clock / "native/image.bit").read_bytes(), "unchanged clock pad")
        rejected["clock_rebound"] = inspect(clock, case, part, moved)["clock_pads"]
    elif case.module == "TraceTop":
        # Retain the same project and pins, but select the other configuration.
        name, expected = "shared", "cycle=1 clk=1"
    else:
        # Change the physical mask only; leave output-side bypass logic untouched.
        masked = produce("mask", 41, mutation="mask")
        require(good.read_bytes() != (masked / "native/image.bit").read_bytes(), "unchanged mask")
        rejected["mask"] = inspect(masked, case, part, pins, rejection="WADDR/MASK/WDATA")["behavior"]
        name, expected = "ram", "RAM[173]"
    edited = produce(name, 41, mutation=name)
    require(good.read_bytes() != (edited / "native/image.bit").read_bytes(), f"unchanged image after {name}")
    rejected[name] = inspect(edited, case, part, pins, rejection=expected)["behavior"]
    restored = produce("restored", 41)
    require(good.read_bytes() == (restored / "native/image.bit").read_bytes(), "image did not recover")
    rejected["recovered"] = inspect(restored, case, part, pins)["behavior"]
    return rejected


def mixed_image(data, folder, part, pins, swapped):
    from .layout import audit
    mixed = folder / "mixed"
    source = folder / "41"
    shutil.copytree(source / "native", mixed, ignore=shutil.ignore_patterns("image.bit"))
    shutil.copyfile(swapped / "native/image.bit", mixed / "image.bit")
    decoded = json.loads((source / "reference/decoded.json").read_text())
    try:
        audit(data, mixed, part, PACKAGES[part], pins, 41, decoded)
    except ValueError as error:
        require(str(error) == "image_sha256 mismatch", error)
        return str(error)
    raise AssertionError("reused an unrelated bitstream")


def replay_after_mode_fault(folder, case, part, pins):
    # Injection changed a disposable ASC bit, not the original image.
    recovered = folder / "mode-restored"
    recovered.mkdir()
    (recovered / "native").mkdir()
    shutil.copyfile(folder / "41/native/image.bit", recovered / "native/image.bit")
    return inspect(recovered, case, part, pins)["behavior"]


def run_case(xumi, data, folder, part, mode):
    from .layout import audit
    package = PACKAGES[part]
    inputs = folder / "inputs"
    inputs.mkdir(parents=True)
    pins, case = fixture(inputs, part, mode)
    write(inputs / "pins.json", dict(part=part, package=package, pins=pins))
    if case.module != "TraceTop":  # both project timing files are already in the manifest
        mhz = {"hx1k": 25, "hx8k": 100, "up5k": 20}[part]
        clocks = ("clk", "probe") if case.multiply else ("clk",)
        timing = "".join(f"    clock {clk} = {mhz}MHz\n" for clk in clocks)
        save_report(new_report(inputs / "board.xumt"), f"timing for {case.module} {{\n{timing}}}\n")
        case.args += ("--timing", "board.xumt")

    def produce(name, seed, *, mutation=None, pads=pins, package=package, reject=False):
        run = folder / name
        run.mkdir()
        src = inputs
        if mutation or pads != pins or reject:
            src = run / "inputs"
            shutil.copytree(inputs, src, ignore=shutil.ignore_patterns("pins.json"))
            write(src / "pins.json", dict(part=part, package=package, pins=pads))
            if mutation == "step":
                file = src / "counter.xum"
                file.write_text(file.read_text().replace("count +% 1", "count +% 3"))
            if mutation == "mask":
                file = src / "ram.xum"
                file.write_text(file.read_text().replace("wdata, we, mask)", "wdata, we, mask ^ 1)"))
            if mutation == "ram":
                file = src / "data.hex"
                words = file.read_text().splitlines()
                words[173] = f"{int(words[173], 16) ^ (1 << 11):04x}"
                file.write_text("\n".join(words) + "\n")
        args = ("--config", "shared") if mutation == "shared" else case.args
        result = implement(xumi, data, src, case.filename, run / "native", seed, *args, reject=reject)
        return result if reject else run

    records, failures = {}, []
    for seed in SEEDS:
        try:
            run = produce(str(seed), seed)
            observed = inspect(run, case, part, pins)
            actual = audit(data, run / "native", part, package, pins, seed, observed)
            write(run / "audit.json", actual)
            records[seed] = dict(audit=actual, behavior=observed["behavior"], pins=len(pins),
                                 lut_sites=len(observed["lut"]), dff=len(observed["dff"]),
                                 ram=observed["ram"], memory=observed["memory"], dsp=observed["dsp"])
            print(part, mode, seed, records[seed]["behavior"], flush=True)
        except Exception:
            failures.append(f"seed {seed}: {traceback.format_exc()}")
            print(part, mode, failures[-1], flush=True)
    outcome = {}
    if 41 in records:
        try:
            outcome = faults(folder, case, part, pins, produce, data)
        except Exception:
            failures.append(f"faults: {traceback.format_exc()}")
            print(part, mode, failures[-1], flush=True)
    return dict(seeds=records, faults=outcome, failures=failures)


def main():
    parser = ArgumentParser()
    for arg in ("xumi", "data", "out"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    results = {}
    for mode in ("counter", "workload"):
        for part, package in PACKAGES.items():
            label = part + "/" + mode
            try:
                results[label] = run_case(args.xumi, args.data / f"{part}-{package}",
                                          args.out / label, part, mode)
            except Exception:
                results[label] = dict(failures=[traceback.format_exc()])
                print(label, results[label]["failures"], flush=True)
    failed = [name for name, result in results.items() if result["failures"]]
    write(args.out / "summary.json", dict(revision=revision, implementation="native",
                                          signoff=False, timing="not_verified", board="not_run",
                                          cases=results, failed=failed))
    require(not failed, ("native image verification failed", failed))


if __name__ == "__main__":
    main()
