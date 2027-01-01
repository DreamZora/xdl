"""Recover physical behavior from each solver's actual images after timing."""
import argparse
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from experiments.fabric import audit_timing as timing
from experiments.stage175.native import check as ice
from experiments.stage175.native import layout as ice_layout
from experiments.stage181.native import check as gm
from experiments.stage186.benchmark.__main__ import save
from experiments.stage186.benchmark.cases import PARTS, SEEDS, require
from experiments.stage192.placement.__main__ import DESIGNS


def decode(root, out, part, name, data, pins, seed):
    image = root / "image.bit"
    if part == gm.PART:
        reference = gm.HERE / f"{name}.pins.json"
        require(timing.read(pins) == timing.read(reference), "wrong GateMate board constraints")
        recovered = gm.decode(image, reference, name, gm.HERE.parent / f"{name}_tb.v", out, probe=True)
        require(recovered["log"].splitlines()[0] == "PASS samples=4125", recovered["log"])
        return gm.audit(data, image, reference, seed, recovered)

    with TemporaryDirectory() as tmp:
        pads, case = ice.fixture(Path(tmp), part, name)
    require(timing.read(pins)["pins"] == pads, "wrong iCE40 board constraints")
    (out / "native").mkdir(parents=True)
    shutil.copyfile(image, out / "native/image.bit")
    recovered = ice.inspect(out, case, part, pads)
    require(recovered["behavior"]["pin_samples"] == 1043, recovered["behavior"])
    return ice_layout.audit(data, root, part, ice.PACKAGES[part], pads, seed, recovered)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--family", choices=DESIGNS, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir()
    part, name = DESIGNS[args.family]
    data = args.data_root / f"{part}-{PARTS[args.family][part]}"
    device = timing.read(data / "device.json")
    timing.check_library(part, device["timing"]["cells"])
    layouts = {}
    for solver in ("negotiated", "branch"):
        for seed in SEEDS:
            root = args.run / "products" / solver / str(seed)
            layouts[solver, seed] = timing.read(root / "layout.json")
    edges = timing.selected_switches(data / "switches.bin", layouts.values(), device)
    rows = []
    for (solver, seed), layout in layouts.items():
        root = args.run / "products" / solver / str(seed)
        out = args.out / f"{solver}-{seed}"
        print("Checking", part, name, solver, seed, flush=True)
        result = decode(root, out, part, name, data, args.run / "inputs/pins.json", seed)
        clocks = timing.audit(root, name if part == gm.PART else f"{part}/{name}", seed, device, layout, edges)
        rows.append(dict(solver=solver, seed=seed, physical=result, timing=clocks))
    save(args.out / "checks.json", dict(part=part, workload=name, checks=rows,
                                        signoff="not_verified", board="not_run"))


if __name__ == "__main__":
    main()
