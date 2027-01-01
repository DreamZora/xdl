"""Compare CPE slots and paths of a routed counter, changing only its device data."""
from collections import Counter
from pathlib import Path
import re
import sys

from experiments.evidence_output import new_report, save_report
from experiments.fabric import audit_timing
from experiments.stage181.native import check
from experiments.stage181.native.connect import Replay
from experiments.stage181.native.cpe import _halves, _uses
from experiments.stage197.quality.__main__ import negative
from experiments.stage197.quality.replay import decode
from experiments.stage197.reference import SEEDS, require
from . import sampled_timing
from .check import TREE, audit


NAME = "pulse_count"
PART = "ccgm1a1-fbga324"
VARIANTS = {"original": PART, "tree": PART + "-tree", "sampled": PART + "-tree-sampled"}


def positions(decoded, pins):
    """Count the same nonzero CPE slots as the suite comparison, including bridges."""
    tiles = Replay(decoded.read_text(), check.signature(pins)).tiles
    slots = {(tile, key.split(".", 1)[0]) for tile, fields in tiles.items()
             for key, value in fields.items() if value and re.match(r"CPE[1-4]\.", key)}
    locations = {}
    for x, y, half, _, fields, tables, registered in _halves(tiles):
        require((x, y) not in locations, ("unexpected sharing", x, y))
        left, right, root = tables
        if half == 1:
            require(fields.get("INIT_L20") == 12, ("missing bypass", x, y))
        if registered:
            require((right, root) == (0, 10) and fields["C_CPE_CLK"] == 2, ("FF input", x, y))
            if half == 2:
                require(fields["C_2D_IN"] == 1, ("upper FF input", x, y))
            role = "dff" if left == 10 else "registered_table"
            if role == "registered_table":
                require(_uses(left, 0) and _uses(left, 1), ("not a two-input capture", x, y))
        elif fields.get(f"C_RAM_O{half}"):
            role = "bridge"
        elif _uses(root, 0) and _uses(root, 1):
            role = TREE
        else:
            require((right, root) == (0, 10), ("unexpected simple LUT", x, y))
            role = "lut"
        locations[x, y] = dict(role=role, x=x, y=y, half=half, tables=tables)
    expected = {(((x+1)//2, (y+1)//2), f"CPE{1 + 2*((x-1)%2) + (y-1)%2}") for x, y in locations}
    require(slots == expected, ("unaccounted CPE", slots ^ expected))
    return list(locations.values())


def run(xumi, data, out):
    out.mkdir()
    inputs = out / "inputs"
    inputs.mkdir()
    check.fixture(NAME, inputs)
    project = inputs / "pulse_count.toml"
    pins = inputs / "pins.json"
    cases = {}
    images = {}
    layouts = {}

    def deliver(tag, variant, seed, design=project, board=pins, sources=check.HERE.parent):
        print("Counter:", tag, seed, flush=True)
        part = data / VARIANTS[variant]
        folder = out / tag
        report = check.implement(xumi, part, board, design, seed, folder)
        image = folder / "image.bit"
        replay = decode(image, board, NAME, folder / "decoded", sources=sources)
        require(replay["pins"] == 7 and replay["routing"] == "independent", replay)
        cells = positions(folder / "decoded/decoded.txt", board)
        roles = Counter(c["role"] for c in cells)
        require(roles["bridge"] == 4 and roles["dff"] + roles["registered_table"] == 4, roles)
        graph = audit(part, folder, report, cells, full_tree=False)
        layouts[tag] = check.read(folder / "layout.json")
        cases[tag] = dict(variant=variant, seed=seed, revision=report["revision"],
                          positions=len(cells), roles=roles, cells=cells, graph=graph,
                          image_bytes=image.stat().st_size, replay=replay)
        check.save(folder / "occupancy.json", cases[tag])
        print("Decoded", len(cells), "positions:", dict(roles), flush=True)
        return image

    for seed in SEEDS:
        for variant in VARIANTS:
            image = deliver(f"{variant}-{seed}", variant, seed)
            if seed == 1:
                images[variant] = image

    faults = negative(out, images, pins)
    swapped = deliver("moved", "sampled", 1, board=out / "swap.json")
    edit = out / "edit"
    edit.mkdir()
    check.fixture(NAME, edit)
    program = edit / "pulse_count.xum"
    source = program.read_text()
    bench = (check.HERE.parent / "pulse_count_tb.v").read_text()
    require(source.count("+% 1") == bench.count("expected + 1;") == 1, "counter source drift")
    program.write_text(source.replace("+% 1", "+% 3"))
    save_report(new_report(edit / "pulse_count_tb.v"), bench.replace("expected + 1;", "expected + 3;"))
    changed = deliver("stride", "sampled", 1, design=edit / project.name, sources=edit)
    for name, image, got in (("moved", swapped, 2), ("stride", changed, 3)):
        old = decode(image, pins, NAME, out / f"reject-{name}", reject=f"after 1: expected 1, got {got}")
        faults[name] = old["result"]
    recovered = deliver("recovered", "sampled", 1)
    require(recovered.read_bytes() == images["sampled"].read_bytes(), "restoration changed bytes")
    check.save(out / "faults.json", faults)

    # The three packages share the unchanged switch binary, including its
    # composite timing index. Scan it once for the union of selected routes.
    identity = None
    for variant, directory in VARIANTS.items():
        part = data / directory
        device = check.read(part / "device.json")
        audit_timing.check_library(device["part"], device["timing"]["cells"])
        if variant == "sampled":
            observed = device["timing"]["cells"]["registered_table"]
            check.save(out / "sampled-timing.json", sampled_timing.verify(observed))
        graph = device["switches_sha256"], device["timing"]["composite"]
        if identity is None:
            identity = graph
            edges = audit_timing.selected_switches(part / "switches.bin", layouts.values(), device)
        require(identity == graph, "different interconnect or composite timing")
        for tag, case in cases.items():
            if case["variant"] != variant:
                continue
            timing = audit_timing.audit(out / tag, NAME, case["seed"], device, layouts[tag], edges)
            case["timing"] = timing
            require(not timing["same_clock_missing"] and not timing["same_clock_negative_slack"], timing)

    check.save(out / "summary.json", dict(cases=cases, board="not_run", signoff="not_verified"))
    for seed in SEEDS:
        baseline = cases[f"original-{seed}"]
        tree = cases[f"tree-{seed}"]
        sampled = cases[f"sampled-{seed}"]
        require(baseline["positions"] == 29, ("counter baseline changed", seed))
        require(tree["roles"][TREE] and tree["positions"] < 29, ("no tree saving", seed))
        require(sampled["roles"]["registered_table"] == 4 and sampled["positions"] < 29,
                ("no sampled saving", seed))


if __name__ == "__main__":
    run(*(Path(arg) for arg in sys.argv[1:]))
