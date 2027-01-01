"""Compare two data revisions using the same isolated producer and pin oracle."""
from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
import shutil
import subprocess
import traceback

from experiments.evidence_output import new_report, save_report
from experiments.stage175.native.layout import ice_bits
from experiments.stage175.native.run import implement
from experiments.stage175.native.verify import require
from .decode import decode, flip_carry


HERE = Path(__file__).resolve().parent
OLD = "icestorm-20250207-xumi-2"
NEW = "icestorm-20250207-lc-1"


def write(path, data):
    save_report(new_report(path), json.dumps(data, indent=2) + "\n")


def read(path):
    return json.loads(path.read_text())


def audit(delivery, device, pins, seed, observed):
    """Only after replay: compare the delivery with what the decoder observed."""
    report = read(delivery / "report.json")
    current = device["schema"] == 2
    revision = NEW if current else OLD
    require(device["revision"] == report["revision"] == revision, "wrong data revision")
    require(report["pins"] == pins and report["seed"] == seed and report["part"] == "hx8k"
            and report["package"] == "ct256" and report["implementation"] == "native",
            "wrong implementation inputs")
    ice_bits(device, (delivery / "image.bit").read_bytes())  # frame ranges and CRC
    circuit = read(delivery / "circuit.json")["cells"]
    placement = read(delivery / "layout.json")["sites"]
    counts = Counter(c["kind"] for c in circuit)
    require(counts == report["resources"], ("resources", counts))
    physical = {}
    for site in device["sites"]:
        if site["kind"] == "lut":
            resource, = site["resources"]
            physical[resource] = site["x"], site["y"], int(site["name"].split("/lut")[1])
    require(len(physical) == len(set(physical.values())) == 7680, "bad physical LC map")
    claimed, sampled = [], []
    for index, cell in zip(placement, circuit, strict=True):
        site = device["sites"][index]
        kind = cell["kind"]
        require(kind == site["kind"], ("wrong mode", cell["name"], site["name"]))
        if "pad" not in site:
            claimed.extend(physical[r] for r in site["resources"])
            if kind in ("dff", "registered_table"):
                sampled.extend(physical[r] for r in site["resources"])
    require(sorted(claimed) == observed["positions"], ("placement", claimed, observed))
    require(sorted(sampled) == observed["registers"] and len(sampled) == 4, "register locations")
    support = observed["address_support"]
    analysis = report["timing_analysis"]
    if current:
        require(counts["registered_table"] == 4 and counts["truth:0000000100011111"] == 1
                and all(len(pins) == 2 for pins in support), ("packing", counts, support))
        require(observed["initial"] == 0 and len(observed["positions"]) == 7, observed)
        require(report["mapping"], "missing selected mapping")
        for index, cell in enumerate(circuit):
            if cell["kind"] != "registered_table":
                continue
            setup = {"I0": 470, "I1": 400, "I2": 372, "I3": 274}
            arcs = {(a["kind"], a["from"], a["to"]): a["delay_ps"]
                    for a in analysis["arcs"] if a["cell"] == index}
            expected = {("setup", pin, "CLK"): setup[pin] for pin in cell["inputs"] if pin != "CLK"}
            expected["tcq", "CLK", "Q"] = 541
            require(arcs == expected, ("packed LC timing", arcs, expected))
    else:
        require(not observed["carry"] and support == [[0]] * 4, "unexpected baseline logic")
    return dict(observed, revision=revision, mapping=report.get("mapping"), resources=counts,
                coverage=analysis["coverage"], locations=len(claimed))


def produce(xumi, data, run, seed, change=None):
    inputs = run / "inputs"
    inputs.mkdir(parents=True)
    shutil.copyfile(HERE / "board.xumt", inputs / "board.xumt")
    pins = read(HERE / "pins.json")
    text = (HERE / "flags.xum").read_text()
    if change == "function":
        require(text.count("x0 ^ x1") == 1, "ambiguous function mutation")
        text = text.replace("x0 ^ x1", "x0 | x1")
    if change == "package":
        pins["package"] = "tq144"
    write(inputs / "pins.json", pins)
    save_report(new_report(inputs / "flags.xum"), text)
    return implement(xumi, data, inputs, "flags.xum", run / "native", seed,
                     "--timing", "board.xumt", reject=change == "package")


def replay(xumi, data, device, run, seed, pins):
    produce(xumi, data, run, seed)
    observed = decode(run / "reference", run / "native/image.bit", pins)
    record = audit(run / "native", device, pins, seed, observed)
    write(run / "audit.json", record)
    return record


def faults(xumi, data, device, out, pins, good):
    reference = out / "41/packed"
    bad = out / "bad-function"
    produce(xumi, data, bad, 41, "function")
    image = (reference / "native/image.bit").read_bytes()
    require((bad / "native/image.bit").read_bytes() != image, "unchanged after OR mutation")
    function = decode(bad / "reference", bad / "native/image.bit", pins,
                      "q row=3 phase=0 x=3 got=1101 expected=1100")
    carry = flip_carry(out / "bad-carry", reference / "reference", pins, good["carry"][0])
    package = produce(xumi, data, out / "bad-package", 41, "package")
    require("package" in package and "tq144" in package, package)
    restored = replay(xumi, data, device, out / "restored", 41, pins)
    require((out / "restored/native/image.bit").read_bytes() == image, "image did not recover")
    return dict(function=function["rejected"], carry=carry, package=package,
                identical=True, restored=restored["samples"])


def main():
    parser = ArgumentParser()
    for name in ("xumi", "legacy", "out"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    out = args.out
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    pins = read(HERE / "pins.json")["pins"]
    current = out / "data/hx8k-ct256"
    old = read(args.legacy / "device.json")
    new = read(current / "device.json")
    require(old["schema"] == 1 and new["schema"] == 2, "wrong comparison")
    require(old["switches_sha256"] == new["switches_sha256"], "routing graph changed")
    results, rejected, failures = {}, {}, {}
    for seed in (1, 7, 41):
        try:
            run = out / str(seed)
            before = replay(args.xumi, args.legacy, old, run / "separate", seed, pins)
            after = replay(args.xumi, current, new, run / "packed", seed, pins)
            saved = before["locations"] - after["locations"]
            require(saved > 0, ("no physical improvement", before, after))
            results[seed] = dict(separate=before, packed=after, saved=saved)
            print(f"seed={seed}: {before['locations']} -> {after['locations']} LC", flush=True)
        except Exception:
            failures[str(seed)] = traceback.format_exc()
            print(failures[str(seed)], flush=True)
    if 41 in results:
        try:
            rejected = faults(args.xumi, current, new, out, pins, results[41]["packed"])
        except Exception:
            failures["faults"] = traceback.format_exc()
            print(failures["faults"], flush=True)
    write(out / "summary.json", dict(revision=revision, part="hx8k", package="ct256", pins=pins,
                                     seeds=results, faults=rejected, failures=failures,
                                     timing="not_verified", board="not_run"))
    require(not failures, ("failed", list(failures)))


if __name__ == "__main__":
    main()
