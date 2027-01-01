"""Compile HX8K logic modes offline from IceStorm 20250207. No design inputs."""
from argparse import ArgumentParser
from collections import Counter
from functools import cache
from hashlib import sha256
import json
from math import ceil
from pathlib import Path

from experiments.fabric.ice.database import Database, TRUTH, coordinate, timing_table
from experiments.fabric.ice.sites import io_sites, logic_sites
from experiments.fabric.ice.timing import _arcs, cell_timing


# Keep dense fixed functions small in this experimental package. Each extra
# stage adds two address bits and quadruples the row count.
LENGTHS = (2, 3, 4)


class ChainDatabase(Database):
    """Retain the chipdb-selected COUT -> I3 mux settings inside each macro."""

    def __init__(self, path, delays, switches):
        self.taps = {}
        super().__init__(path, "8k", "ct256", delays, switches)

    def connect(self, switches, delays, args, rows):
        super().connect(switches, delays, args, rows)
        x, y, dst = map(int, args[:3])
        if self.tiles[x, y] != "logic" or not self.names[dst].endswith("/in_3"):
            return
        for end in LENGTHS:
            if dst != self.wires[x, y, f"lutff_{end}/in_3"]:
                continue
            for values, source in rows:
                if int(source) == self.wires[x, y, f"lutff_{end - 1}/cout"]:
                    key = x, y, end
                    if key in self.taps:
                        raise ValueError(f"ambiguous carry exit {key}")
                    self.taps[key] = [
                        2 * self.layout.address(x, y, *coordinate(bit)) + int(value)
                        for bit, value in zip(args[3:], values, strict=True)
                    ]


def logic(db):
    for site in logic_sites(db):
        yield site
        if site["kind"] == "lut":
            x, y = site["x"], site["y"]
            pins = site["pins"].copy()
            pins["CLK"] = db.wires[x, y, "lutff_global/clk"]
            pins["Q"] = pins.pop("O")
            # The LUT fixes LC[9] low. Enable it for this alternative and
            # claim the same tile clock polarity as an ordinary rising FF.
            enable, = site["writes"]
            yield dict(site, name=site["name"].replace("/lut", "/sample"),
                       kind="registered_table", pins=pins,
                       writes=[enable | 1, 2 * db.bit(x, y, "NegClk")])


@cache
def equation(length, initial):
    def evaluate(row):
        carry = initial
        for _ in range(length):
            a, b = row & 1, (row >> 1) & 1
            carry = (a & b) | ((a | b) & carry)
            row >>= 2
        return str(carry)
    return "truth:" + "".join(evaluate(row) for row in range(1 << (2 * length)))


def chains(db):
    for (x, y), tile in db.tiles.items():
        if tile != "logic":
            continue
        for end in LENGTHS:
            pins = {f"I{i}": db.wires[x, y, f"lutff_{i // 2}/in_{1 + i % 2}"]
                    for i in range(2 * end)}
            pins["O"] = db.wires[x, y, f"lutff_{end}/out"]
            resources = [db.resource(x, y, slot) for slot in range(end + 1)]
            # B1[49] selects the tile below. With that path off, CarryInSet
            # supplies the first CIN. COUTs are hardwired to the next CIN.
            writes = [2 * db.layout.address(x, y, 1, 49)]
            writes.extend(2 * db.bit(x, y, f"LC_{slot}", 8) + 1 for slot in range(end))
            writes.extend(db.taps[x, y, end])
            # Reserve the extraction LC too. Its LUT forwards I3, bypassing
            # the register. No internal net is exposed as a fabric output.
            writes.append(2 * db.bit(x, y, f"LC_{end}", 9))
            writes.extend(2 * db.bit(x, y, f"LC_{end}", field) + (row >> 3)
                          for row, field in enumerate(TRUTH))
            for initial in (0, 1):
                yield dict(name=f"X{x}Y{y}/carry{end}_{initial}", kind=equation(end, initial),
                           x=x, y=y, resources=resources, pins=pins,
                           writes=writes + [2 * db.bit(x, y, "CarryInSet") + initial])


def timing(path, delays):
    model = cell_timing(path, multiply=False)
    cells = model["cells"]
    del cells["ram_old_256x16"], cells["ram_fall_256x16"]
    arcs = _arcs(path)
    lc = "LogicCell40"
    setup = {}
    for i in range(4):
        setup[f"I{i}"] = ceil(max(arcs[lc, "SETUP", f"{edge}:in{i}", "posedge:clk"]
                                 for edge in ("posedge", "negedge")))
    cells["registered_table"] = dict(setup=setup, tcq=cells["dff"]["tcq"])
    # Estimate one intra-tile chain: operand-to-carry, remaining stages,
    # the exit mux and the I3 -> O path in the extraction LC.
    exit_ps = delays["InMux"] + arcs[lc, "IOPATH", "in3", "lcout"]
    stage_ps = arcs[lc, "IOPATH", "carryin", "carryout"]
    for length in LENGTHS:
        comb = {}
        for i in range(2 * length):
            first = arcs[lc, "IOPATH", f"in{1 + i % 2}", "carryout"]
            comb[f"I{i}"] = {"O": ceil(first + (length - 1 - i // 2) * stage_ps + exit_ps)}
        for initial in (0, 1):
            cells[equation(length, initial)] = dict(comb=comb)
    model["source"] += "; intra-tile carry estimate includes exit InMux and I3"
    return model


def prepare(chipdb, out):
    path = chipdb / "timings_hx8k.txt"
    delays = timing_table(path)
    out.mkdir()
    with (out / "switches.bin").open("xb") as switches:
        db = ChainDatabase(chipdb / "chipdb-8k.txt", delays, switches)
    sites = [*io_sites(db), *logic(db), *chains(db)]
    counts = Counter(s["kind"] for s in sites)
    if ((db.count, db.switches, db.layout.bits) != (135174, 1652480, 1079808)
            or any(counts[key] != 7680 for key in ("lut", "dff", "registered_table"))
            or any(counts[equation(n, c)] != 960 for n in LENGTHS for c in (0, 1))
            or counts["input"] != 206 or counts["output"] != 206 or not counts["clock"]):
        raise ValueError("unexpected HX8K-CT256 geometry")
    with (out / "switches.bin").open("rb") as stream:
        checksum = sha256()
        while chunk := stream.read(1 << 20):
            checksum.update(chunk)
    data = dict(schema=2, part="hx8k", package="ct256", revision="icestorm-20250207-lc-1",
                switches_sha256=checksum.hexdigest(), lut_inputs=4, bits=db.layout.bits, wires=db.count,
                ones=sorted(set(db.defaults())), recipe=db.layout.recipe,
                sites=sites, timing=timing(path, delays))
    with (out / "device.json").open("x", encoding="ascii") as stream:
        json.dump(data, stream, separators=(",", ":"))
        stream.write("\n")
    print(json.dumps(dict(revision=data["revision"], wires=db.count, switches=db.switches,
                          bits=db.layout.bits, sites=counts)))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--chipdb", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.chipdb, args.out)
