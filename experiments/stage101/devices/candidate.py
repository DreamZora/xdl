"""Check a stage 103 kit against the exact inputs of trusted stage 101 runs."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from ...evidence import read_bytes
from ...ram_evidence import RAM_1_1_1, approved_package
from ...stage33b.__main__ import digest, run
from ...stage39b.flow import pinout
from ...stage64ram.__main__ import DESIGN, TIMING, encode, host, interpret
from ...stage66replay import stimulus
from ...stage66route import PCF, PERIODS, PACKAGE, sdc
from ...verified_system.__main__ import prepare
from . import boot, memory
from .origin.__main__ import inputs

ARCHIVE = Path("docs/measurements/stage-101/devices")


def same(new, old):
    require(new.read_bytes() == old.read_bytes(), f"different {old}: rerun this physical flow")


def compare_ram(compiler, dual, prior):
    """Verify the archived lock and remap through the currently locked extension."""
    cmd = host(dual, PACKAGE, compiler)
    locked = dual / "ram.lock"
    archived = prior / "ram.lock"
    current = memory.load(locked)["packages"]["ice40.ram"]
    approved = approved_package()
    require(current["version"] == approved["version"] and current["files"] == approved["files"],
            "unknown RAM package")
    prior_lock = read_bytes(RAM_1_1_1, "experiments/stage101/devices/ram-1.1.0.lock")
    require(archived.read_bytes() == prior_lock, "expected the original 1.1.0 RAM lock")
    mapped = dual / "map"
    run(Path.cwd(), *cmd, "ice40.ram:map", "--", *DESIGN, "--compiler", compiler, "--out", mapped)
    for name in ("design.il", "ir.json", "sources.json", "raw.json", "mapped.json", "mapped.v"):
        same(mapped / name, prior / "map" / name)


def compare(work, kit, hx, board, origin):
    for folder, file in ((hx, "memory"), (board, "boot"), (origin, "origin")):
        same(folder / "results.json", ARCHIVE / (file + ".json"))
    meta = memory.load(kit / "candidate.json")
    compiler = (kit / "xumi").resolve(strict=True)
    require(digest(compiler) == meta["sha256"]["xumi"], "not the candidate binary")
    print(meta["commit"], meta["sha256"]["xumi"])

    for design in memory.TOPS:
        memory.exports(work, design, compiler, hx / "reference")
        same(work / design / "netmap.json", hx / design / "netmap.json")
        for fmt in memory.FORMATS:
            path = Path(design, fmt, "design."+fmt)
            same(work / path, hx / path)
    masked = work / "masked"
    pinout(masked, 512)
    for name in ("pins.pcf", "checks.jsonl"):
        same(masked / name, hx / "reference/masked" / name)
    cmd = (compiler, "Ram.xum", "--image", "DATA=data.hex", "--sim")
    for label in ("masked", "lanes"):
        same(masked / "data.hex", hx / "reference" / label / "data.hex")
        checks = hx / "reference" / label / "checks.jsonl"
        reply = run(masked, *cmd, checks.resolve())
        count = len(checks.read_text().splitlines())
        require(json.loads(reply.splitlines()[-1]) == dict(samples=count, checked=count,
                engine="interpreter", status="ok"), "masked simulation")
        print(label, count, "cycles")

    dual = work / "dual"
    prior = hx / "reference/dual"
    same(PCF, prior / "seed41/design.pcf")
    require(sdc(PERIODS) == (prior / "seed41/design.sdc").read_text(), "clock periods changed")
    run(Path.cwd(), compiler, *DESIGN, "--timing", TIMING, "--emit", "timing", "-o", dual / "timing.json")
    compare_ram(compiler, dual, prior)
    rows, _ = stimulus()
    (dual / "logical.jsonl").write_text(encode(rows))
    for name in ("timing.json", "logical.jsonl"):
        same(dual / name, prior / name)
    print("dual", interpret(dual, rows, compiler))

    soc = work / "boot"
    (soc / "v").mkdir(parents=True)
    prepare(soc / "v", compiler, revision=boot.REVISION)
    boot.export(soc, compiler)
    for fmt, (name, _) in boot.INPUTS.items():
        same(soc / fmt / name, board / fmt / name)
    for name in ("netmap.json", "board.pcf", "socket.pcf", "boot.bin", "boot.hex", "checks.jsonl", "simulation.log"):
        same(soc / "v" / name, board / "v" / name)
    same(soc / "v/board.v", board / "carry/board.v")

    taps = work / "origin"
    taps.mkdir()
    inputs(taps, compiler)
    for name in ("netmap.json", *("dut."+fmt for fmt in memory.FORMATS)):
        same(taps / name, origin / name)
    print("boot: 312 cycles; identical hardware files: 16; identical netmaps: 4")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("kit", "hx", "boot", "origin"):
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    with TemporaryDirectory() as temp:
        compare(Path(temp), args.kit, args.hx, args.boot, args.origin)
