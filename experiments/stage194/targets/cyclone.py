"""Read selected Mistral data records without building or calling its tools."""

import io
import lzma
import math
import re

from .common import check


PART = "5CSEBA6U23I7"
SCLK = "SCLK.015.000.0000"


def variant(model):
    check("U23 variant", model["v"], "se120b")
    check(PART, (model["pkg"], model["temp"], model["sg"]), ("u23", "I", "7"))


def package(audit):
    models = {}
    for line in audit.read("mistral", "data/models.txt").splitlines():
        if line.startswith(("model ", "variant ")):
            _, name, *fields = line.split()
            if name in (PART, "5CSEBA4U23I7", "se120b"):
                models[name] = dict(f.split(":", 1) for f in fields)
    audit.reject("U23 variant", "se50b", variant, models["5CSEBA4U23I7"])
    variant(models[PART])
    check("se120b", models["se120b"]["die"], "sx120f")
    packages = audit.read("mistral", "data/sx120f-pkg.txt")
    u23 = packages.split("\nu23 ")[1].split("\nf31 ")[0].splitlines()[1:]
    pins = {row[2]: row[3:] for row in map(str.split, u23)}
    check("U23 balls", (len(pins), len(u23)), (672, 672))
    iobs = audit.read("mistral", "data/sx120f-iob.txt").splitlines()
    gpio = {row[1] for row in map(str.split, iobs) if row[2] == "gpio"}
    for pin, block, bank in (("V11", "032.000.0", "3B"), ("AH17", "064.000.2", "4A")):
        check(pin, pins[pin][:2], ["gpio:" + block, "ioblock:" + bank])
        check("GPIO " + block, block in gpio, True)
    delays = {pin: next((s[2:] for s in pins[pin] if s.startswith("d:")), None)
              for pin in ("V11", "AH17")}
    check("package d", delays, {"V11": None, "AH17": "76"})
    return dict(model=models[PART], variant=models["se120b"], balls=len(pins), pin_d=delays)


def clocks(kind, table):
    x_sel, x_inv = (6, 10) if kind == "lab" else (2, 3)
    for i, (y_sel, y_inv) in enumerate(((45, 44), (43, 43), (41, 41))):
        for role, x, y in (("sel", x_sel, y_sel), ("inv", x_inv, y_inv)):
            key = f"clk{i}_{role}"
            check(f"{kind}.{key}", table[key], f"{x}.{y}")


def local_bits(audit):
    locations = {}
    for kind, old_sel in (("lab", "10.44"), ("mlab", "3.44")):
        def load(source):
            rows = audit.read(source, f"data/{kind}-mux.txt").splitlines()
            return {row[1]: row[3] for row in map(str.split, rows)
                    if row and row[0] == "g" and row[1].startswith(("clk0_", "clk1_", "clk2_"))}, rows

        old, _ = load("old_mistral")
        audit.reject(f"{kind}.clk0_sel", old_sel, clocks, kind, old)
        current, lines = load("mistral")
        clocks(kind, current)
        locations[kind] = current
        if kind == "lab":
            mask, = [line.split()[3:] for line in lines if line.startswith("i lut_mask ")]
            check("LAB mask", (len(mask), len(set(mask)), mask[0], mask[-1]), (64, 64, "2.5", "17.7"))
    return locations


def compressed(audit, name):
    # The route and line tables are large. Retain only the required node.
    data = audit.data("mistral", "data/" + name + ".txt.xz")
    return lzma.open(io.BytesIO(data), "rt", encoding="utf-8")


def node(audit, suffix):
    with compressed(audit, "sx120f-" + suffix) as stream:
        row, = [line.split()[1:] for line in stream if line.startswith(SCLK + " ")]
    return row


def route_pattern(tables, index, x0, y0):
    # Read integer literals in the three constant tables, never C++ expressions.
    def numbers(name):
        body = tables.split("::rmux_" + name + "[")[1].split("= {")[1].split("};")[0]
        return [int(v, 0) for v in re.findall(r"0x[0-9a-fA-F]+|[0-9]+", body)]

    width, count, _, default, xy, start, _ = numbers("patterns")[index * 7:(index + 1) * 7]
    codes = numbers("vals")[start:start + count]
    offsets = numbers("xy")[2 * xy:2 * (xy + width)]
    positions = [(x0 + x, y0 + y) for x, y in zip(offsets[::2], offsets[1::2])]
    return codes, default, positions


def pattern6(audit):
    tables = audit.read("mistral", "libmistral/cv-rpats.cc")
    codes, default, positions = route_pattern(tables, 6, 1472, 1156)
    check("pattern 6 codes", (codes, default), ([1, 2, 4, 8, 16], 16))
    check("pattern 6 positions", positions, [(1472 + i, 1156) for i in range(5)])
    return codes, default, positions


def selections(slots, codes, default):
    for slot, source in enumerate(("GCLK.000.036.0004", "RCLK.000.018.0018", "GCLKFB.022.018.0000")):
        check(f"SCLK slot {slot}", slots.get(slot), source)
    connected = {codes[slot]: source for slot, source in slots.items()}
    check("SCLK default", connected.get(default), None)
    return connected


def region(audit):
    mode, *sources = node(audit, "r")
    check(SCLK, mode, "6:1472_1156")
    codes, default, positions = pattern6(audit)
    slots = {int(k): v for k, v in (item.split(":") for item in sources)}
    check("SCLK source count", (len(sources), len(slots)), (3, 3))
    missing = slots.copy()
    del missing[1]
    audit.reject("SCLK slot 1", None, selections, missing, codes, default)
    connected = selections(slots, codes, default)
    check("SCLK driver", node(audit, "d"), ["sclk"])
    line = node(audit, "l")
    check("SCLK first branch", line[6], "0:SCLKB1.015.018.0000:0")
    corners = []
    with compressed(audit, "driver-models") as stream:
        for row in stream:
            if "sclk.driver" not in row:
                continue
            grade, temp, kind, driver, *values = row.split()
            if (grade, kind, driver) == ("7", "table2", "sclk.driver"):
                check(temp + " samples", len(values), 121)
                check(temp + " finite", all(math.isfinite(float(x)) for x in values), True)
                corners.append(temp)
    check("grade 7 sclk.driver", corners, ["n55", "n40", "0", "85", "100", "125"])
    return dict(node=SCLK, positions=positions, sources=connected, default=default, table2_temps=corners)


def inspect(audit):
    return dict(package=package(audit), clocks=local_bits(audit), regional=region(audit))
