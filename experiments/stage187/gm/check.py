"""Compare physical CPE occupancy and behavior recovered from two native images."""

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import shutil
import sys

from experiments.evidence_output import new_report, save_report
from experiments.stage175.native.layout import routing
from experiments.stage181.native.check import decode, implement, read, require, save
from experiments.stage181.native.connect import Replay
from experiments.stage181.native.cpe import _halves, _uses
from experiments.stage181.native.frames import config_bits


HERE = Path(__file__).resolve().parent
PINS = HERE / "pins.json"
PROJECT = HERE / "tree_gate.toml"
BENCH = HERE / "bench.v"
TREE = "table_tree:2,2"


def physical(decoded, pins):
    """Count positions, including the output bridge, using gmunpack fields only."""
    tiles = Replay(decoded.read_text(), read(pins)["pins"]).tiles
    locations = {}
    for x, y, half, _, fields, tables, registered in _halves(tiles):
        require((x, y) not in locations, f"two active halves at {x},{y}")
        if registered:
            role = "dff"
        elif fields.get(f"C_RAM_O{half}", 0):
            role = "bridge"
        elif all(_uses(table, i) for table in tables for i in (0, 1)):
            role = TREE
        else:
            role = "lut"
        if half == 1:
            require(fields.get("INIT_L20", 0) == 12, f"missing lower bypass at {x},{y}")
        locations[x, y] = dict(role=role, x=x, y=y, half=half, tables=tables)
    return list(locations.values())


def audit(data, folder, report, locations, *, full_tree=True):
    """Only after independent replay, cross-check selected sites, routes and all image bits."""
    actual = config_bits(folder / "image.bit")
    device = read(data / "device.json")
    require(len(actual) == device["bits"] == 6166960, "wrong die size")
    require(device["revision"] == report["revision"], "wrong device revision")
    cells = read(folder / "circuit.json")["cells"]
    layout = read(folder / "layout.json")
    require(Counter(c["kind"] for c in cells) == report["resources"], "resource mismatch")
    expected = bytearray(len(actual))
    for bit in device["ones"]:
        expected[bit] = 1
    assigned = set()

    def assign(write):
        bit, value = divmod(write, 2)
        require(bit not in assigned or expected[bit] == value, f"bit {bit} in conflict")
        expected[bit] = value
        assigned.add(bit)

    occupied = set()
    drivers, sinks, pads = {}, [], {}
    placed = []
    for cell, index in zip(cells, layout["sites"], strict=True):
        site = device["sites"][index]
        kind = cell["kind"]
        require(kind == site["kind"], (cell["name"], site["name"]))
        for resource in site["resources"]:
            require(resource not in occupied, f"occupied twice: {resource}")
            occupied.add(resource)
        if "pad" in site:
            pads[cell["name"]] = site["pad"]
        else:
            placed.append((kind, site["x"], site["y"]))
        if kind == TREE:
            pins = cell["inputs"].keys()
            require(pins <= {"I0", "I1", "I2", "I3"} and len(cell["params"]) == 12, cell)
            if full_tree:
                require(len(pins) == 4, cell)
        for pin, net in cell["outputs"].items():
            require(net not in drivers, f"multiple drivers at {net}")
            drivers[net] = site["pins"][pin]
        for pin, net in cell["inputs"].items():
            sinks.append((net, site["pins"][pin]))
        for write in site.get("writes", []):
            assign(write)
        for bit, row in zip(cell["params"], site.get("params", []), strict=True):
            require(bit in (0, 1) and row, "invalid parameter")
            for write in row:
                assign(write if bit else write ^ 1)
    recovered = [(s["role"], s["x"], s["y"]) for s in locations if s["role"] != "bridge"]
    require(sorted(placed) == sorted(recovered), (placed, recovered))
    require(pads == report["pins"], "pad assignment mismatch")
    paths = routing(data / "switches.bin", layout["routes"], drivers, sinks,
                    actual, assign, device["wires"])
    require(paths["records"] == 7003384 and paths["switches"] == report["switches"], paths)
    if actual != expected:
        first = next(i for i, bit in enumerate(actual) if expected[i] != bit)
        raise ValueError(f"image mismatch at physical bit {first}")
    return dict(bits=len(actual), assigned=len(assigned), resources=len(occupied), paths=paths)


def reject_missing_row(xumi, candidate, out):
    # Remove one row at the far edge, not necessarily on the chosen path.
    with TemporaryDirectory() as tmp:
        bad = Path(tmp)
        corrupt = read(candidate / "device.json")
        site = corrupt["sites"][-1]
        require(site["kind"] == TREE, site["kind"])
        site["params"].pop()
        with (bad / "device.json").open("x") as dest:
            json.dump(corrupt, dest, separators=(",", ":"))
        shutil.copyfile(candidate / "switches.bin", bad / "switches.bin")
        error = implement(xumi, bad, PINS, PROJECT, 1, out / "invalid", reject=True)
        require("E_DEVICE_DATA" in error and site["name"] in error
                and "table tree needs 12 parameter rows" in error, error)
        return error


def run_seed(xumi, root, out, seed):
    out.mkdir()
    baseline = root / "ccgm1a1-fbga324"
    candidate = root / "ccgm1a1-fbga324-tree"

    def replay(tag, *, data=candidate, pins=PINS, project=PROJECT, bench=BENCH):
        print(f"Seed {seed}: implement and decode {tag}", flush=True)
        folder = out / tag
        report = implement(xumi, data, pins, project, seed, folder)
        decoded = out / f"decode-{tag}"
        observed = decode(folder / "image.bit", pins, "tree_gate", bench, decoded)
        require(observed["log"].splitlines()[0] == "PASS samples=16", observed)
        require(observed["clock"] == "clk" and len(observed["pins"]) == 6, observed)
        locations = physical(decoded / "decoded.txt", pins)
        expected = {"dff": 1, "bridge": 1, **({"lut": 3} if data == baseline else {TREE: 1})}
        require(Counter(s["role"] for s in locations) == expected, (expected, locations))
        graph = audit(data, folder, report, locations)
        result = dict(revision=report["revision"], seed=report["seed"], positions=len(locations),
                      locations=locations, graph=graph, timing=report["timing"],
                      coverage=report["timing_analysis"]["coverage"], replay=observed,
                      image_bytes=report["image_bytes"], image_sha256=report["image_sha256"])
        save(out / f"{tag}.json", result)
        print(tag, result["positions"], "CPE positions", flush=True)
        return result

    cases = {"baseline": replay("baseline", data=baseline), "tree": replay("tree")}
    saved = cases["baseline"]["positions"] - cases["tree"]["positions"]
    require(saved == 2, cases)
    original = (out / "tree/image.bit").read_bytes()

    def reject_old(tag, row):
        image = out / tag / "image.bit"
        require(image.read_bytes() != original, f"{tag}: unchanged image")
        failure = decode(image, PINS, "tree_gate", BENCH, out / f"reject-{tag}",
                         reject=f"after {row}:")
        return failure["log"].splitlines()[0]

    edit = out / "edit"
    edit.mkdir()
    for path in (PROJECT, HERE / "tree_gate.xumt"):
        shutil.copyfile(path, edit / path.name)
    source = (HERE / "tree_gate.xum").read_text()
    require(source.count("^") == 1 and BENCH.read_text().count("5f6c") == 1, "fixture drift")
    save_report(new_report(edit / "tree_gate.xum"), source.replace("^", "|"))
    save_report(new_report(edit / "bench.v"), BENCH.read_text().replace("5f6c", "ffec"))
    cases["truth"] = replay("truth", project=edit / PROJECT.name, bench=edit / "bench.v")
    cases["truth"]["old_oracle"] = reject_old("truth", 7)

    moved = read(PINS)
    pads = moved["pins"]
    pads["a"], pads["b"] = pads["b"], pads["a"]
    save(edit / PINS.name, moved)
    cases["swap"] = replay("swap", pins=edit / PINS.name)
    cases["swap"]["old_oracle"] = reject_old("swap", 1)

    if seed == 1:
        cases["missing_row"] = reject_missing_row(xumi, candidate, out)

    cases["recovered"] = replay("recovered")
    require(original == (out / "recovered/image.bit").read_bytes(), "recovery changed image")
    return dict(cases=cases, saved_positions=saved)


def run(xumi, root, out):
    out.mkdir()
    seeds = {}
    for seed in (1, 7, 41):
        seeds[seed] = run_seed(xumi, root, out / str(seed), seed)
    save(out / "summary.json", dict(seeds=seeds, board="not_run"))


if __name__ == "__main__":
    run(*(Path(arg) for arg in sys.argv[1:]))
