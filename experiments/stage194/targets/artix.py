"""Cross-check a 35T part against its shared 50T grid and local feature tables."""

import csv
import json

from .common import check


PART = "xc7a35tcpg236-1"


def part_id(part):
    check("IDCODE", part["idcode"], 56807571)


def address(tile, token):
    # Frame minors are relative to the column; alias displacement is in words.
    minor, index = map(int, token.removeprefix("!").split("_"))
    word, bit = divmod(index, 32)
    word -= tile.get("alias", {}).get("start_offset", 0)
    if not 0 <= word < tile["words"]:
        check("local word", word, f'0..{tile["words"] - 1}')
    if not 0 <= minor < tile["frames"]:
        raise ValueError(f"frame minor outside column: {minor}")
    return int(tile["baseaddr"], 16) + minor, tile["offset"] + word, bit, int(token[0] != "!")


def lut(tile, features):
    for i in range(64):
        field = f"CLBLL_L.SLICEL_X0.ALUT.INIT[{i:02}]"
        positions = [address(tile, t) for t in features.get(field, [])]
        minor = (32, 33, 35, 34)[((i >> 3) & 1) * 2 + (i & 1)]
        bit = 15 - 4 * (i >> 4) - ((i >> 1) & 3)
        check(field, positions, [(0x00400100 + minor, 51, bit, 1)])
    return positions[0]


def ioi_edges(read):
    pips = json.loads(read("tile_type_LIOI3.json"))["pips"]
    fixed = dict(row.split() for row in read("ppips_lioi3.db").splitlines())
    bits = {row.split()[0] for row in read("segbits_lioi3.db").splitlines()}
    sources = {}
    missing, no_delay = [], []
    for n, source in enumerate(("IOI_BYP3_0", "IOI_BYP4_0", "IOI_BYP4_1", "IOI_BYP3_1")):
        dest = f"IOI_IMUX_RC{n}"
        pip = pips[f"LIOI3.{source}->{dest}"]
        check(dest, (pip["src_wire"], pip["dst_wire"], pip["is_directional"]), (source, dest, "1"))
        sources[dest] = pip["src_wire"]
        key = f"LIOI3.{dest}.{source}"
        if key not in fixed and key not in bits:
            missing.append(dest)
        if n >= 2:
            check(key, fixed.get(key), "always")
        if pip["src_to_dst"]["delay"] is None:
            no_delay.append(dest)
    check("LIOI3 missing mappings", missing, ["IOI_IMUX_RC0", "IOI_IMUX_RC1"])
    check("LIOI3 missing delays", no_delay, [f"IOI_IMUX_RC{i}" for i in range(4)])
    return sources, dict(missing_mapping=missing, delay_null=no_delay)


def part_record(read):
    # Match only the two records in the pinned mapping format; no YAML evaluation.
    parts = read("mapping/parts.yaml").splitlines()
    start = parts.index(PART + ":") + 1
    check(PART, parts[start:start + 3], ["  device: xc7a35t", "  package: cpg236", "  speedgrade: '1'"])
    devices = read("mapping/devices.yaml").splitlines()
    check("fabric", devices[devices.index('"xc7a35t":') + 1], '  fabric: "xc7a50t"')
    return json.loads(read(PART + "/part.json"))


def inspect(audit):
    def read(path):
        return audit.read("xray", "artix7/" + path)

    part = part_record(read)
    audit.reject("IDCODE", 56803475, part_id, json.loads(read("xc7a50tcpg236-1/part.json")))
    part_id(part)
    grid = json.loads(read("xc7a50t/tilegrid.json"))
    pins = {r["pin"]: r for r in csv.DictReader(read(PART + "/package_pins.csv").splitlines())}
    for pin, bank, site in (("W5", "34", "IOB_X1Y26"), ("U16", "14", "IOB_X0Y3")):
        row = pins[pin]
        check(pin, (row["bank"], row["site"]), (bank, site))
        check(site, grid[row["tile"]]["pin_functions"][site], row["pin_function"])
    check("W5 clock", pins["W5"]["pin_function"], "IO_L12P_T1_MRCC_34")

    buses = part["global_clock_regions"]["bottom"]["rows"]["0"]["configuration_buses"]
    columns = buses["CLB_IO_CLK"]["configuration_columns"]
    tile = grid["CLBLL_L_X2Y25"]["bits"]["CLB_IO_CLK"]
    check("CLB column 2", (columns["2"]["frame_count"], tile["frames"]), (36, 36))
    features = {key: bits for key, *bits in map(str.split, read("segbits_clbll_l.db").splitlines())}
    missing = features.copy()
    last = "CLBLL_L.SLICEL_X0.ALUT.INIT[63]"
    del missing[last]
    audit.reject(last, [], lut, tile, missing)
    last_location = lut(tile, features)

    tile = grid["LIOB33_SING_X0Y0"]["bits"]["CLB_IO_CLK"]
    check("alias", tile["alias"]["sites"], {"IOB33_Y0": "IOB33_Y0"})
    pullups = {key: bits for key, *bits in map(str.split, read("segbits_liob33.db").splitlines())}
    audit.reject("local word", -1, address, tile, pullups["LIOB33.IOB_Y1.PULLTYPE.PULLUP"][0])
    writes = [address(tile, t) for t in pullups["LIOB33.IOB_Y0.PULLTYPE.PULLUP"]]
    check("Y0 pullup", writes, [(0x400026, 0, 28, 0), (0x400026, 0, 30, 1), (0x400027, 0, 29, 1)])
    slice_count = sum(kind in ("SLICEL", "SLICEM") for t in grid.values() for kind in t["sites"].values())
    _, gaps = ioi_edges(read)
    return dict(idcode=part["idcode"], grid_slices=slice_count, pins=[pins["W5"], pins["U16"]], lut_bits=64,
                init63=last_location, pullup=writes, lioi3=gaps)
