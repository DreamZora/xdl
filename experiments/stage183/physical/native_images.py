"""Sealed variations for the native producer and two independent image decoders."""

from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import tomllib

from experiments.evidence_output import new_report, save_report


HERE = Path(__file__).resolve().parent
TARGETS = {"hx8k": "ct256", "ccgm1a1": "fbga324"}
TOP = "receipt_meter"
VARIANTS = ("original", "triple", "repin", "restored")
FIRST = {
    "original": "cycle=5 clk=1 want=10011 got=10001",
    "triple": "cycle=5 clk=1 want=10001 got=10011",
    "repin": "cycle=5 clk=1 want=10001 got=11000",
}


def require(condition, why):
    if not condition:
        raise AssertionError(why)


def read(path):
    return json.loads(path.read_bytes())


def record(path, payload):
    save_report(new_report(path), json.dumps(payload, indent=2) + "\n")


def constraints(part):
    pins = read(HERE / f"{part}.json")
    require(pins["part"] == part and pins["package"] == TARGETS[part], pins)
    if part == "hx8k":
        assignment = re.findall(r"^set_io (\S+) (\S+)$", (HERE / "hx8k.pcf").read_text(), re.M)
    else:
        assignment = re.findall(r'^Pin_(?:in|out) "(\S+)" Loc = "(\S+)";$',
                                (HERE / "ccgm1a1.ccf").read_text(), re.M)
    require(pins["pins"] == dict(assignment) and len(assignment) == 10, pins)
    return pins


def inputs(path, part, variant):
    # Reuse the real files. The producer must not see the scores, testbench or
    # previous products, even when building the variant with a different bill.
    source = path / "physical"
    source.mkdir(parents=True)
    for name in ("receipt_meter.xum", "period.xumt", "build.toml"):
        shutil.copyfile(HERE / name, source / name)
    original = tomllib.loads((HERE / "xumi.toml").read_text())
    del original["tests"]
    require(original == tomllib.loads((source / "build.toml").read_text()), "build inputs diverged")
    design = (HERE.parent / "audit.xum").read_text()
    config = constraints(part)
    pins = config["pins"]
    if variant == "triple":
        require(design.count("total +% 1") == 1, "expected the unit increment")
        design = design.replace("total +% 1", "total +% 3")
    elif variant == "repin":
        pins["count[0]"], pins["count[3]"] = pins["count[3]"], pins["count[0]"]
    elif variant == "wrong_package":
        config["package"] = "wrong"
    elif variant == "duplicate_pad":
        pins["count[0]"] = pins["count[3]"]
    if variant != "missing_leaf":
        save_report(new_report(path / "audit.xum"), design)
    record(path / "pins.json", config)
    return config


def device_data(part):
    data = Path(os.environ["DATA_ROOT"]) / f"{part}-{TARGETS[part]}"
    require(all(p.is_file() and not p.is_symlink() for p in data.iterdir()), data)
    return data


def rejects(xumi, part):
    from experiments.stage175.native.run import implement

    data = device_data(part)
    rejected = {}
    for fault, reasons in (
        ("wrong_package", ("E_DEVICE_DATA",)),
        ("duplicate_pad", ("E_IMPLEMENT", "E_DEVICE_DATA")),
        ("missing_leaf", ("audit.xum",)),
    ):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "input"
            inputs(source, part, fault)
            message = implement(xumi, data, source, "physical/build.toml",
                                Path(tmp) / "invalid", 1, reject=True)
            require(any(tag in message for tag in reasons), (fault, message))
            rejected[fault] = message
    return rejected


def produce(xumi, part, row, seed):
    from experiments.stage175.native.run import implement

    source, chip = row / "input", row / "chip"
    expected = inputs(source, part, row.name)
    implement(xumi, device_data(part), source, "physical/build.toml", chip, seed)
    report = read(chip / "report.json")
    for key, value in dict(**expected, schema=1, status="ok", implementation="native",
                           seed=seed, board="not_run", timing="not_verified").items():
        require(report[key] == value, (seed, row.name, key, value, report.get(key)))
    require(report["revision"] and report["image_bytes"] == (chip / "image.bit").stat().st_size, report)
    constraints = report["constraints"]
    clock, = constraints["clocks"]
    require(report["project"] and report["top"] == TOP and report["independent_readback"] == "not_run"
            and set(report["sources"]) == {"receipt_meter.xum", "../audit.xum"}
            and set(report["timing_files"]) == {"period.xumt"}
            and set(report["data_sha256"]) == {"device.json", "switches.bin"}, report)
    require(clock["port"] == "clk" and clock["period_ns"] == "100"
            and len(constraints["clock_bindings"]) == 1
            and constraints["clock_bindings"][0]["instance"] == "receipt_meter.ledger"
            and constraints["clock_bindings"][0]["root_port"] == "clk", constraints)
    cells = read(chip / "circuit.json")["cells"]
    count = Counter(cell["kind"] for cell in cells)
    require(count["clock"] == 1 and count["input"] == 4 and count["output"] == 5
            and count["lut"] > 0 and count["dff"] == 5 and count == report["resources"], count)
    return dict(seed=seed, variant=row.name, revision=report["revision"], timing=report["timing"],
                resources=count, image_bytes=report["image_bytes"], project=report["project"],
                period_ns=clock["period_ns"], unknown_switch_delays=report["unknown_switch_delays"])


def compare(seed_dir):
    def unchanged(variant, name):
        return ((seed_dir / variant / "chip" / name).read_bytes()
                == (seed_dir / "original/chip" / name).read_bytes())

    for variant in ("triple", "repin", "restored"):
        require(unchanged(variant, "circuit.json") == (variant != "triple"), (variant, "circuit"))
        require(unchanged(variant, "image.bit") == (variant == "restored"), (variant, "image"))
        if variant != "triple":
            require(unchanged(variant, "layout.json") == (variant == "restored"), (variant, "layout"))
    return dict(new_logic=True, new_placement=True, exact_recovery=True)


def ice40(work, image, pins, bench, reject):
    from experiments.stage175.native.verify import command, decode

    work.mkdir()
    info = decode(work, image, "hx8k", "ct256", pins["pins"], TOP, {"count", "pending"})
    require(info["independent_routing"] and len(info["dff"]) == 5
            and info["clock_pads"] == [pins["pins"]["clk"]], info)
    shutil.copyfile(bench, work / "bench.v")
    command(work, "iverilog", "-g2005", "-DNO_ICE40_DEFAULT_ASSIGNMENTS",
            "-s", "bench", "-o", "sim.vvp", "chip.v", "bench.v", "cells_sim.v")
    text = command(work, "vvp", "-N", "sim.vvp", fail=reject is not None)
    save_report(new_report(work / "replay.log"), text)
    return info


def replay(part, files, wrong=False):
    # No netlist, producer database, routing or report enters this workspace.
    variant = files.name
    destination = files / ("mismatch" if wrong else "replay")
    with TemporaryDirectory() as tmp:
        transfer = Path(tmp)
        image = shutil.copyfile(files / "chip/image.bit", transfer / "image.bit")
        pins = read(files / "input/pins.json")
        if wrong and variant == "repin":
            pins = constraints(part)
        record(transfer / "pins.json", pins)
        bench = transfer / "bench.v"
        source = (HERE / "bench.v").read_text()
        triple = (variant == "triple") if not wrong else (variant == "original")
        if triple:
            require(source.count("INCREMENT = 1;") == 1, "test increment not found")
            source = source.replace("INCREMENT = 1;", "INCREMENT = 3;")
        save_report(new_report(bench), source)
        reject = FIRST[variant] if wrong else None
        output = transfer / "reference"
        destination.mkdir(parents=True)
        try:
            if part == "hx8k":
                response = ice40(output, image, pins, bench, reject)
            else:
                from experiments.stage181.native.check import decode
                response = decode(image, transfer / "pins.json", TOP, bench, output, reject=reject)
                require(response["clock"] == "clk" and response["routing"] == "independent"
                        and response["counts"]["dff"] == 5, response)
        finally:
            for src in (bench, transfer / "pins.json", output / "replay.log", output / "reference.log",
                        output / "chip.v", output / "recovered.asc", output / "replay.v", output / "decoded.txt"):
                if src.is_file():
                    shutil.copyfile(src, destination / src.name)
        text = (output / "replay.log").read_text()
        if wrong:
            require(reject in text and "PASS samples=" not in text, (variant, text[:512]))
            return dict(rejected_first=reject)
        expected = f"PASS samples=67 cycles=34 count={6 if triple else 2}"
        require(text.splitlines().count(expected) == 1, (variant, text[:512]))
        response["behavior"] = dict(status="checked", observations=67, count=6 if triple else 2)
        record(destination / "decode.json", response)
    return dict(observations=67, count=6 if triple else 2, independent_routing=True)


def graph(part, row, seed):
    data = device_data(part)
    chip = row / "chip"
    pins = row / "input/pins.json"
    decoded = read(row / "replay/decode.json")
    if part == "hx8k":
        from experiments.stage175.native.layout import audit
        return audit(data, chip, part, "ct256", read(pins)["pins"], seed, decoded)
    from experiments.stage181.native.check import audit
    # Restore the decoder's Counter and physical position tuples after JSON storage.
    decoded["counts"] = Counter(decoded["counts"])
    decoded["sites"] = [tuple(pos) for pos in decoded["sites"]]
    return audit(data, chip / "image.bit", pins, seed, decoded)


def mixed_report(part, last, seed):
    from experiments.stage175.native.layout import load

    # Cross-wire reports that identify the same pins, seed and device but
    # correspond to two different working circuits. Keep both originals intact.
    with TemporaryDirectory() as tmp:
        mixed = Path(tmp)
        for name in ("report.json", "circuit.json", "layout.json", "image.bit"):
            which = "triple" if name == "report.json" else "original"
            shutil.copyfile(last / which / "chip" / name, mixed / name)
        try:
            load(device_data(part), mixed, part, TARGETS[part], constraints(part)["pins"], seed)
        except ValueError as exc:
            require("image_sha256 mismatch" in str(exc), exc)
        else:
            raise AssertionError("mixed native receipt accepted")
    return dict(rejected="mixed_native_receipt")
