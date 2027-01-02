"""Offline-only independent checks for isolated LOGIC mode table fields."""
import json
from pathlib import Path
import re
import sys

import check as reference
import projection
from fixtures import CAL, TEST, FIELDS, SAMPLES, role
from frames import check
from readback import delta, payload, reject, truth


def output(pin, kind, lane):
    expected = ("f" if kind == "F" else "fx") + f"[{lane}]"
    check(pin == expected, "output lane")


def identity(root, tile, field, value):
    """Require active logic on the requested lane, not merely the right location."""
    z, kind, lane = field
    memory = z in (0, 1)
    model = "mslice" if memory else "lslice"
    x, y = re.fullmatch(r"x(\d+)y(\d+)", tile).groups()
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
    log = (root/"td.log").read_text(errors="replace")
    check("Build number = 6.2.3.218141" in log and not re.search("error:|warning:", log, re.I), "tool")
    check("import_device eagle_s20.db -package EG4S20NG88 -speed NA" in log and
          "set_param flow thread 1" in log and "set_param place seed 1" in log, "tool options")
    check(f"{int(memory)} mslices, {int(not memory)} lslices, 5 pads, 0 brams, 0 dsps" in log,
          "cell counts")
    pips, = re.findall(r"Init pips completely, net num: 6, pip num: (\d+)", log)
    check(int(pips) > 0, "switches")
    props = dict(re.findall(r"^(\w+)\s+\w+\s+true\s+(\S+)", log, re.M))
    check([props[k] for k in ("PLACED_COL", "PLACED_ROW", "PLACED_OFFSET")] == [x, y, str(z)],
          "placement")
    check(props["MODE"] == "LOGIC" and props["TESTMODE"] == "OFF", "mode")
    if memory:
        check(props["ALUTYPE"] == "NONE" and props["MSFXMUX"] == "OFF", "M mux")
    else:
        for i in range(2):
            check([props[f"{k}{i}"] for k in ("CMIMUX", "DEMUX", "LSFMUX", "LSFXMUX")] ==
                  ["C", "D", "LUTF", "LUTG"], "L mux")
    keys = ["0", "1"] if memory else ["F0", "F1", "G0", "G1"]
    tables = {"INIT_LUT" + key: "16'b" + "0"*16 for key in keys}
    target = "INIT_LUT" + ("" if memory else kind) + str(lane)
    init = truth({i for i in range(16) if value >> i & 1})
    tables[target] = init
    check(tables.items() <= props.items(), "INIT")
    pins = dict(re.findall(r"^RUN-1001 :\s+\d+\s+\|\s+(\S+)\s+\|\s+\[\s*\d+\s+\d+\]\s+\|\s+(\S+)",
                           log, re.M))
    for pin in "abcd":
        check(pins[f"{pin}[{lane}]"] == pin + "_dup_1" and pins[f"{pin}[{1-lane}]"] == "_al_n0",
              "input lane")
    driver, = [pin for pin, name in pins.items() if name == "y_dup_1"]
    output(driver, kind, lane)

    td = root/"td"
    views = [pips]
    for stage in ("gate", "route"):
        area = (td/(stage+".area")).read_text()
        counts = dict(re.findall(r"^#(\w+)\s+(\d+)", area, re.M))
        check(dict(lut="2", reg="0", pad="5", bram="0").items() <= counts.items(), "area")
        if stage == "route":
            pads = re.findall(r"^\s*(\w+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33\s", area, re.M)
            check(sorted(pads) == [(pin, "INPUT", str(i)) for i,pin in enumerate("abcd", 2)]
                  + [("y","OUTPUT","10")], "pad order")
        text = (td/(stage+".v")).read_text()
        check(text.count("EG_PHY_"+model.upper()+" #(") == 1 and text.count("EG_PHY_PAD #(") == 5,
              "netlist type")
        check(all(text.count(f".{key}({raw})") == 1 for key, raw in tables.items()), "netlist INIT")
        for pin in "abcd":
            pair = [pin+"_dup_1", "1'b0"]
            if lane == 0:
                pair.reverse()
            check(f".ipad({pin}),\n    .di({pin}_dup_1)" in text and
                  f".{pin}({{" + ",".join(pair) + "})" in text, "netlist inputs")
        port, order = re.search(r"\.(fx?)\(\{([^\}]+)\}\)", text).groups()
        check(order.split(",")[1-lane] == "y_dup_1" and
              re.search(r"\.do\(\{(?:open_n\d+,){3}y_dup_1\}\),\s*\.opad\(y\)", text), "netlist output")
        output(f"{port}[{lane}]", kind, lane)
        views.append(text[text.index("module truth_probe"):].replace(f".{target}({init})", "."+target))
    pnl = (td/"design.pnl").read_text()
    block = pnl.split("\tinstance element\n")[1].split("\n\t}")[0]
    check(f"model {model};" in block and f"location {tile}_{z};" in block and "MODE:LOGIC" in block,
          "PNL placement")
    check(all(block.count(key+"="+raw) == 1 for key,raw in tables.items()), "PNL INIT")
    nets = {}
    for group in pnl.split("\n\tnet ")[1:]:
        name = group.splitlines()[0].strip()
        route = group.split("\n\t\troute\n\t\t{\n")[1].split("\n\t\t}")[0]
        entries = re.findall(r"^\s*([^,\s]+),([^;\s]+);$", route, re.M)
        check(name not in nets and entries and len(entries) == len(route.splitlines()), "PNL net")
        nets[name] = entries
    check(nets.keys() == {"_al_n0", *(pin+"_dup_1" for pin in "abcdy")}, "net set")
    for pin in "abcd":
        check(nets[pin+"_dup_1"][-1][1] == f"{tile}.slice[{z}].{pin}[{lane}]", "PNL input")
    check(nets["y_dup_1"][0][0] == f"{tile}.slice[{z}].{driver}", "PNL output")
    views.append(pnl[pnl.index("Pnl Version:"):].replace(target+"="+init,target))
    sdf = (td/"route.sdf").read_text()
    check("(TIMESCALE 1ps)" in sdf, "SDF units")
    count = sdf.count("INTERCONNECT"), sdf.count("IOPATH")
    if count == (10, 9):
        for pin in "abcd":
            check(f"IOPATH {pin}[{lane}] {driver} " in sdf, "SDF LUT pin")
        check(f"INTERCONNECT element/{driver} y_syn_2/do[0]" in sdf, "SDF output")
    else:
        check(count == (5, 5) and (kind,lane) == ("G",1) and "element" not in sdf, "SDF coverage")
    views.append(re.sub(r"^\s*\(DATE [^\n]+$", "", sdf, flags=re.M))
    return views, count


def group(tile, field, samples):
    images = {}
    base = None
    for name, value in samples.items():
        parent = "/test" if tile != CAL else ("/first" if name == "first" else "/labels")
        root = Path(parent)/tile/role(*field)/name
        view, count = identity(root, tile, field, value)
        if base is None:
            base = view
        check(view == base, "other property, ordered route or SDF changed")
        images[name] = payload((root/"td/design.bit").read_bytes())
    return images, count


def changed(pair, base):
    result = set()
    for frame, d in delta(pair, base).items():
        while d:
            result.add(3904*frame + 3904 - (d & -d).bit_length())
            d &= d-1
    return result


def recover(frames, rows, expected):
    check(len(set(rows)) == len(rows) == 16, "row coverage")
    value = 0
    for i, address in enumerate(rows):
        frame, pos = divmod(address, 3904)
        value |= (frames[frame][pos//8] >> (7 - pos % 8) & 1) << i
    check(value == expected, "truth mismatch")


def calibration(field):
    # Build a response code for each input row without consulting the collector.
    masks = (1, 2, 12, 8, 16)
    original = 0x0962
    tags = {i: sum((((i+1) & m).bit_count() % 2) << k for k,m in enumerate(masks))
            for i in range(16)}
    values = dict(first=original)
    for k in range(5):
        values[f"plane{k}"] = original ^ sum(1 << i for i in range(16) if tags[i] >> k & 1)
    images, count = group(CAL, field, values)
    observed = {}
    for k in range(5):
        for pos in changed(images[f"plane{k}"], images["first"]):
            observed[pos] = observed.get(pos, 0) | (1<<k)
    check(len(observed) == 16 and set(observed.values()) == set(tags.values()), "missing labels")
    by_tag = {v:k for k,v in observed.items()}
    rows = [by_tag[tags[i]] for i in range(16)]
    for name, value in values.items():
        recover(images[name], rows, value)
    return rows, count


def train():
    original, inverted, *_ = reference.calibration()
    check(not any(inverted), "M polarity")
    m0 = [3904*f + 3903-b for f,b in original]
    prior = json.loads(Path("/m.json").read_text())["rows"]
    # At each target the old prediction covered only M.F0. Its 16 rows must
    # give one common displacement relative to the observed training tile.
    shift = {}
    for tile in TEST:
        displacement = {a-b for a,b in zip(prior[tile+"z0"],m0,strict=True)}
        check(len(displacement) == 1, "ambiguous tile")
        shift[tile], = displacement
    # M1.F0 was paired with M0.F0 by the earlier inverse controls.
    old = [payload(Path("/m1",name,"td/design.bit").read_bytes()) for name in ("first","inverse")]
    seen = set(m0) | changed(*old)
    check(len(seen) == 32, "M.F0 coverage")
    fields = {}
    for field in FIELDS:
        print("calibrating", role(*field), file=sys.stderr, flush=True)
        rows, _ = calibration(field)
        check(not seen.intersection(rows), "overlap")
        seen.update(rows)
        fields[role(*field)] = rows
    check(len(seen) == 192, "full tile")
    text = Path("/template").read_text()
    for tile in TEST:
        for key, rows in fields.items():
            addresses = [a + shift[tile] for a in rows]
            check(min(addresses) >= 0 and max(addresses) < 1259*3904, "range")
            folder = Path("/model")/tile/key
            folder.mkdir(parents=True)
            with (folder/"device.toml").open("x") as f:
                f.write(text.replace('"@rows"', json.dumps(addresses)))
    with Path("/model/shift.json").open("x") as f:
        json.dump(shift, f)
    print(json.dumps(fields))


def faults(native, sample, field_rows, other_rows, source_pnl):
    swapped = field_rows.copy()
    swapped[0], swapped[1] = swapped[1], swapped[0]
    wrong = bytearray(sample)
    wrong[-6] ^= 1
    driver, = re.findall(r"\.slice\[2\]\.(fx?\[1\]),", source_pnl)
    check(driver == "fx[1]", "control outlet")
    rejected = [
        reject("truth mismatch", recover, native, swapped, 0x0962),
        reject("row coverage", recover, native, field_rows[:-1], 0x0962),
        reject("truth mismatch", recover, native, field_rows, 0xF69D),
        reject("truth mismatch", recover, native, other_rows, 0x0962),
        reject("output lane", output, driver.replace("fx", "f"), "G", 1),
        reject("CRC 1258", projection.frames, wrong),
    ]
    output(driver, "G", 1)
    recover(projection.frames(sample), field_rows, 0x0962)
    return rejected


def verify():
    fields = json.loads(Path("/fields.json").read_text())
    shifts = json.loads(Path("/shift.json").read_text())
    expected = dict(first=0x0962, inverse=0xF69D, other=0xA6C5)
    reports = {}
    rejected = []
    for tile in TEST:
        for field in FIELDS:
            name = role(*field)
            print("checking", tile, name, file=sys.stderr, flush=True)
            images, sdf = group(tile, field, expected)
            rows = [p + shifts[tile] for p in fields[name]]
            actual = changed(images["inverse"], images["first"])
            check(actual == set(rows), "position")
            changes = {}
            for case, value in expected.items():
                root = Path("/native")/tile/name/case/"delivery"
                raw = (root/"image.bit").read_bytes()
                _, timing = projection.circuit(root, value)
                check(timing["coverage"]["missing_paths"] == 4, "no measured timing")
                native = projection.frames(raw)
                if case == "first":
                    base = native
                # Compare both sides against the separate logical expectation.
                recover(native, rows, value)
                recover(images[case], rows, value)
                check(sum(int.from_bytes(b, "big").bit_count() for b in native) == value.bit_count(),
                      "unexpected configuration outside table")
                diff = delta(native, base)
                check(diff == delta(images[case], images["first"]), "additional frame differences")
                bits = sum(item.bit_count() for item in diff.values())
                check(bits == (value ^ expected["first"]).bit_count(), "bit count")
                changes[case] = bits
                if tile == TEST[0] and name == "z2_G1" and case == "first":
                    path = Path("/test")/tile/name/case/"td/design.pnl"
                    other = [v + shifts[tile] for v in fields["z2_F1"]]
                    rejected = faults(native, raw, rows, other, path.read_text())
            reports[tile+"_"+name] = dict(changes=changes, frames=len({a//3904 for a in rows}),
                                          interconnect=sdf[0], iopath=sdf[1])
    check(len(rejected) == 6 and len(reports) == 20, "complete controls")
    return dict(revision=projection.REVISION, initial_controls=60, fields=len(fields),
                native_images=60, validation_controls=60, observed_sites=reports,
                rejected=rejected, restored=True)


if __name__ == "__main__":
    if sys.argv[1] == "train":
        train()
    elif sys.argv[1] == "verify":
        print(json.dumps(verify(), indent=2))
