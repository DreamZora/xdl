"""Run the explicitly locked RAM package, including incomplete and violated checks."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from ..stage64ram.__main__ import DESIGN, TIMING, host, run
from ..stage66route import PACKAGE, PCF, SEEDS
from . import ARCHIVE, read, validate


def check(work, compiler):
    work.mkdir(parents=True, exist_ok=True)
    require(not any(work.iterdir()), "expected empty workspace")
    share = Path(os.environ["XUMI_ICE_ROOT"])/"share"
    task = [*host(work, PACKAGE, compiler), "ice40.ram:timing", "--", *DESIGN, "--compiler", compiler]
    lock = read(work/"ram.lock")
    cases, rejected = {}, {}

    def invoke(out, seed=41, *, timing=TIMING, pcf=PCF, models=share, code=3, compare=False):
        return run(*task, "--timing", timing, "--pcf", pcf, "--share", models, "--seed", str(seed),
                   "--out", out, *(["--check"] if compare else []), code=code)

    tight = work/"tight.xumt"
    tight.write_text(TIMING.read_text().replace("10ns", "1ns"))
    for seed, timing in [(s, TIMING) for s in SEEDS] + [(41, tight)]:
        name = f"seed{seed}" if timing == TIMING else "violated"
        out = work/name
        for compare in (False, True):
            reply = json.loads(invoke(out, seed, timing=timing, code=3 if timing == TIMING else 1, compare=compare))
            require(reply == {k: read(out/"coverage.json")[k] for k in
                              ("status", "seed", "failed_clocks", "negative_estimates")}, "CLI disagrees")
        cases[name] = validate(out, seed, lock, tight=timing == tight)

    def reject(name, reason, **kwargs):
        out = work/("seed41" if kwargs.get("compare") else "rejected")
        error = invoke(out, code=2, **kwargs)
        require(error.startswith("E_RAM_TIMING:") and reason in error, error)
        require(kwargs.get("compare") or not out.exists(), "published failed analysis")
        rejected[name] = reason

    for name, old, new, reason in (
        ("domain", "offer relative rising(tx_clk)", "offer relative rising(rx_clk)", "budget disagrees"),
        ("missing", "    input offer relative rising(tx_clk) min 0.1ns max 0.2ns\n", "", "incomplete"),
        ("fraction", "10ns", "10.0005ns", "unsupported clock"),
    ):
        path = work/f"{name}.xumt"
        path.write_text(TIMING.read_text().replace(old, new))
        reject(name, reason, timing=path)
    pins = work/"bad.pcf"
    pins.write_text(PCF.read_text().split("\n", 1)[1])
    reject("missing_pin", "PCF port set", pcf=pins)
    pins.write_text(PCF.read_text().replace("address[0] 42", "address[0] 80"))
    reject("duplicate_pin", "duplicate pin", pcf=pins)
    fake = work/"models"
    db = fake/"nextpnr/ice40/chipdb-1k.bin"
    db.parent.mkdir(parents=True)
    db.write_bytes(b"unverified")
    reject("other_model", "unverified HX1K", models=fake)
    reject("seed", "positive 32-bit seed", seed=0)
    for name in ("design.sdf", "coverage.json", "paths.json"):
        file = work/"seed41"/name
        saved = file.read_bytes()
        file.write_bytes(saved+b"\n")
        reject(name, f"different file: {name}", compare=True)
        require(file.read_bytes() == saved+b"\n", "verification overwrote input")
        file.write_bytes(saved)
    reject("stale_constraint", "different file:", compare=True, timing=tight)
    return dict(package=lock["packages"]["ice40.ram"]["files"], cases=cases, rejected=rejected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        data = check(args.out or Path(temp), args.compiler)
    if args.compare:
        require(data == read(ARCHIVE), "RAM package results changed")
        print("66 RAM coverage: 3 incomplete layouts, 1 violated clock, 11 rejected inputs")
    else:
        print(json.dumps(data, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
