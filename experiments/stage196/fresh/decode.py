"""Read only customer pins, the two sealed physical specifications and real image bytes."""
from argparse import ArgumentParser
from itertools import product
import json
from pathlib import Path


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def passage(raw, part, variant):
    check(len(raw) == 2, "wrong length")
    reform = variant == "function"
    swap = variant == "pins"
    # The two serial orders are different. Keep the physical row decoders
    # independent of the device authoring language and its logical parameter IDs.
    if part == "reed":
        b = [int(bit) for byte in raw for bit in f"{byte:08b}"]
        check(b[8] and b[9], "split trunk open")
        check(b[10] + b[11] == 1 and b[11] == swap, "blocked pad")
        check(b[12], "beam open")
        check(b[13] and b[14] and not b[15], "output isolation")
        pins = dict(ticket="U", blocked="X" if b[11] else "V", beam="W", unlock="R", alarm="T")
        switches = dict(ticket=["rod", "sail"], blocked=["hollow" if b[11] else "ridge"],
                        beam=["reedbed"], rush=["plume"], sedge=["tuft"])
        slots = ["rush", "sedge"]
        taps = 2 if variant == "split" else 1

        def table(start):
            offsets = (3, 0, 2, 1) if reform else (3, 2, 0, 1)
            return [1 - b[start+offset] for offset in offsets]

        permit, alarm = table(0), table(4)
        tables = {"rush": permit, "sedge": alarm}
    else:
        b = [(byte >> i) & 1 for byte in raw for i in range(8)]
        check(b[15], "reserved bit")
        check(b[14] and b[4], "gate enable")
        check(b[6] and b[7] and b[8], "inverted spine open")
        check(b[9] + b[10] == 1 and b[10] == swap, "blocked pad")
        check(b[11] and b[12] and b[13], "missing branch")
        pins = dict(ticket="B3", blocked="A3" if b[10] else "A2", beam="A1", unlock="B2", alarm="B1")
        gate = "stipe" if b[5] else "frond"
        slots = ["blade", gate]
        switches = dict(ticket=["stem", "shore", "deep"], blocked=["cape" if b[10] else "bay"],
                        beam=["inlet_ray"], blade=["dune"])
        switches[gate] = ["surf"]
        taps = 0
        permit = [b[i] for i in (1, 3, 2, 0)]
        alarm = [0, 1, 1, b[5] ^ reform]
        tables = {"blade": permit, gate: "truth:" + "".join(map(str, alarm))}

    values = []
    for row, (ticket, blocked, beam) in enumerate(product(range(2), repeat=3), 1):
        # On kelp the two physical endpoints invert the same negative trunk.
        lead = ticket if part == "reed" else 1 - (1 - ticket)
        out = [permit[lead + 2*blocked], alarm[lead + 2*beam]]
        want = [int(ticket > blocked), int((ticket + beam) >= 1 if variant == "logic"
                                           else ticket != beam)]
        check(out == want, f"row {row}: {(ticket, blocked, beam)} expected {want}, got {out}")
        values.append(out)
    return dict(pins=pins, gates=slots, functions=tables, edges=switches, tap=taps, values=values)


def tally(raw, variant):
    check(len(raw) == 5, "wrong length")
    gates = []
    for row, shift in (("S", 4), ("C", 0)):
        fields = [(v >> shift) & 15 for v in raw]
        check(sum(n & 1 for n in fields) == 1, f"{row} driver count")
        check(all(n in (0, 15) for n in fields), f"{row} incomplete connection")
        gates.append(row + str(fields.index(15)))
    s, c = gates
    odd = "1001" if variant == "wrong" and s == "S4" else "0110"
    values = []
    for row, (x, y) in enumerate(product(range(2), repeat=2), 1):
        address = x + 2*y
        count = int(odd[address]) + 2 * int("0001"[address])
        check(count == x+y, f"row {row}: {(x,y)} counted {count}")
        values.append(count)
    pins = dict(x="D", y="B", clk="A", ones="E", twos="C")
    edges = dict(x=[s+"x", c+"x"], y=[s+"y", c+"y"])
    edges.update({s: [s+"z"], c: [c+"z"]})
    functions = {s: "truth:" + odd, c: "truth:0001"}
    return dict(pins=pins, gates=gates, functions=functions, edges=edges, values=values)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("image", type=Path)
    cli.add_argument("part", choices=("reed", "kelp", "juniper"))
    cli.add_argument("variant")
    args = cli.parse_args()
    data = args.image.read_bytes()
    result = tally(data, args.variant) if args.part == "juniper" else passage(data, args.part, args.variant)
    print(json.dumps(result))
