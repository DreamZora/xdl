"""Read explicit physical labels and behavioral LUT5 implementations separately."""
from pathlib import Path
import json
import re

from frames import check, crc16
from fixtures import PAIRS
from readback import payload, delta, reject
from reader import changed
import projection


def shape(root, z, lane, tile, behavioral):
    check(json.loads((root/"sample.json").read_bytes())["steps"][0]["exit_code"] == 0, "TD exit")
    log = (root/"td.log").read_text(errors="replace")
    check("Build number = 6.2.3.218141" in log and not re.search("error:|warning:", log, re.I), "tool")
    check("import_device eagle_s20.db -package EG4S20NG88 -speed NA" in log and
          "set_param flow thread 1" in log and "set_param place seed 1" in log, "tool options")
    check("0 mslices, 1 lslices, 6 pads, 0 brams, 0 dsps" in log, "single L")
    props = dict(re.findall(r"^(\w+)\s+\w+\s+true\s+(\S+)", log, re.M))
    check(f'x{props["PLACED_COL"]}y{props["PLACED_ROW"]}' == tile and
          props["PLACED_OFFSET"] == str(z) and props["MODE"] == "LOGIC" and
          props[f"LSFMUX{lane}"] == "FUNC5", "mode and placement")
    td = root/"td"
    pnl = (td/"design.pnl").read_text()
    area = (td/"route.area").read_text()
    pads = re.findall(r"^\s*(\w+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+LVCMOS33\s", area, re.M)
    check(sorted(pads) == [(pin,"INPUT",str(num)) for pin,num in zip("abcde", (2,3,4,5,11))]
          + [("y","OUTPUT","10")], "pin order")
    check("#reg" in area and re.search(r"^#reg\s+0\s",area,re.M), "unregistered")
    check("model lslice;" in pnl and f"LSFMUX{lane}:FUNC5" in pnl and
          f"location {tile}_{z};" in pnl, "PNL mode")
    timing = re.sub(r"^\s*\(DATE [^\n]+$", "", (td/"route.sdf").read_text(), flags=re.M)
    check(timing.count("INTERCONNECT") == 12 and timing.count("IOPATH") == 11, "SDF coverage")
    gate = (td/"gate.v").read_text()
    route = (td/"route.v").read_text()
    for pin in "abcde":
        check(f",{tile}.slice[{z}].{pin}[{lane}];" in pnl, "PNL input")
        check(f"IOPATH {pin}[{lane}] f[{lane}]" in timing, "SDF path")
        check(all(f".ipad({pin}),\n    .di({pin}_dup_1)" in text for text in (gate,route)), "pad")
    check(f"{tile}.slice[{z}].f[{lane}]," in pnl, "PNL driver")
    stages = (route,) if behavioral else (gate, route)
    for text in stages:
        check(text.count("EG_PHY_LSLICE #(") == 1 and f'.LSFMUX{lane}("FUNC5")' in text
              and '.MODE("LOGIC")' in text, "netlist mode")
        for pin in "abcde":
            pair, = re.findall(r"\."+pin+r"\(\{([^}]+)\}\)", text)
            check(pair.split(",")[1-lane] == pin+"_dup_1", "LUT input")
        outputs, = re.findall(r"\.f\(\{([^}]+)\}\)", text)
        wire = outputs.split(",")[1-lane]
        check(re.search(r"\.do\(\{(?:open_n\d+,){3}"+re.escape(wire)+r"\}\),\s*\.opad\(y\)", text),
              "output driver")
    f, g = (int(re.findall(rf"\.INIT_LUT{kind}{lane}\(16'b([01]{{16}})\)", route)[0], 2)
            for kind in "FG")
    if not behavioral:
        for kind, mask in zip("FG", (f, g), strict=True):
            key = f"INIT_LUT{kind}{lane}"
            bits = f"16'b{mask:016b}"
            check(f".{key}({bits})" in gate and f"{key}={bits}" in pnl and props[key] == bits,
                  "physical initial value")
            gate = gate.replace(f".{key}({bits})", key)
            route = route.replace(f".{key}({bits})", key)
            pnl = pnl.replace(f"{key}={bits}", key)
    signature = [text[text.index("module truth_probe"):] for text in (gate,route)]
    signature.extend([pnl[pnl.index("Pnl Version:"):], timing])
    return f, g, gate, signature, payload((td/"design.bit").read_bytes())


def recover(data, rows, expected):
    check(len(rows) == 32 and len(set(rows)) == 32, "both halves")
    observed = 0
    for i, address in enumerate(rows):
        frame, position = divmod(address, 3904)
        bit = data[frame][position//8] >> (7 - position % 8) & 1
        observed |= bit << i
    check(observed == expected, "logical row")


def displacement():
    def mask(source):
        return changed(payload((source/"first/td/design.bit").read_bytes()),
                       payload((source/"inverse/td/design.bit").read_bytes()))
    # Infer the single-row step from the same earlier M.F0 training pair.
    origin = mask(Path("/origin"))
    down = mask(Path("/down"))
    step = min(down) - min(origin)
    check(len(origin) == 16 and {a+step for a in origin} == down, "position controls")
    return step


def native(folder, value):
    cells = json.loads((folder/"circuit.json").read_text())["cells"]
    lut, = [c for c in cells if c["kind"] == "lut"]
    output, = [c for c in cells if c["kind"] == "output"]
    pins = {c["name"]:c["outputs"]["O"] for c in cells if c["kind"] == "input"}
    check(len(cells) == 7 and len(set(pins.values())) == 5, "five inputs")
    check(lut["inputs"] == {f"I{i}": pins[p] for i,p in enumerate("abcde")}, "input assignment")
    check(lut["outputs"]["O"] == output["inputs"]["I"] and output["name"] == "y", "output")
    check(lut["params"] == [(value >> i)&1 for i in range(32)], "native LUT5")
    report = json.loads((folder/"report.json").read_text())
    check(report["board"] == "not_run" and report["switches"] == 6 and
          report["timing_analysis"]["coverage"]["missing_paths"] == 5, "projection")
    raw = (folder/"image.bit").read_bytes()
    data = projection.frames(raw)
    check(sum(int.from_bytes(block, "big").bit_count() for block in data) == value.bit_count(),
          "unexplained content")
    return raw, data


def verify():
    fields = json.loads(Path("/fields.json").read_text())
    def addresses(z, lane, shift):
        return [a + shift for kind in "FG" for a in fields[f"z{z}_{kind}{lane}"]]
    step = displacement()
    counts = {}
    for mask in ("A6C50962", "0962A6C5"):
        f, g, gate, _, td = shape(Path("/logic")/mask, 3, 0, "x1y54", True)
        check(gate.count("AL_MAP_LUT5 #(") == 1 and f".INIT(32'h{mask.lower()})" in gate
              and all(f".{pin}({pin}_dup_1)" in gate for pin in "abcde"), "logical table")
        value = int(mask,16)
        low_first = f | (g << 16)
        high_first = g | (f << 16)
        check(low_first == value and high_first != value, "E polarity")
        recover(td, addresses(3, 0, 2*step), value)
        counts[mask] = dict(f_low_errors=(value ^ low_first).bit_count(),
                            g_low_errors=(value ^ high_first).bit_count())
    shift = json.loads(Path("/shift.json").read_text())["x3y54"]
    seen = {}
    rejected = []
    expected = dict(first=0xA6C50962, low=0xA6C50D62, high=0x62D90D62, restore=0xA6C50962)
    for z,lane in PAIRS:
        field = f"z{z}_{lane}"
        rows = addresses(z, lane, shift)
        counts_by_case = {}
        for case, value in expected.items():
            f,g,_,signature,td = shape(Path("/func")/field/case, z, lane, "x3y54", False)
            check(f | (g << 16) == value, "physical equation")
            folder = Path("/native")/field/case/"delivery"
            raw, data = native(folder, value)
            if case == "first":
                original, prior, previous, baseline, expected_reference = signature, td, data, raw, value
            check(signature == original, "changed routing, delay or mode")
            if case == "restore":
                check(raw == baseline, "rollback")
            if field == "z2_0" and case == "first":
                bad = bytearray(raw)
                unrelated = next(i for i in range(3904) if i not in rows)
                bad[8 + unrelated//8] ^= 1 << (7 - unrelated%8)
                bad[496:498] = crc16(bad[2:6] + bad[8:496]).to_bytes(2, "big")
                def compare(image):
                    check(delta(projection.frames(image), data) == {}, "extra payload")
                rejected = [reject("logical row", recover, data, rows[16:]+rows[:16], value),
                            reject("logical row", recover, data, rows, f|(f<<16)),
                            reject("logical row", recover, data, addresses(z, 1, shift), value),
                            reject("extra payload", compare, bad)]
                compare(raw)
            recover(td, rows, value)
            recover(data, rows, value)
            check(delta(td, prior) == delta(data, previous), "whole delta")
            changed_rows = changed(td, prior)
            counts_by_case[case] = [len(changed_rows & set(region)) for region in (rows[:16],rows[16:])]
            check(changed_rows == {rows[i] for i in range(32) if (expected_reference ^ value) >> i & 1},
                  "cross-half pollution")
            prior, previous = td, data
            expected_reference = value
        seen[field] = counts_by_case
    return dict(revision=projection.REVISION, behavioral=counts, changed_rows=seen,
                controls=16, native=16, rows=32, rejected=rejected, restored=True)
