"""Recover logic from the HX8K image and public chip data, not the delivery."""
from pathlib import Path
import re
import shutil

from experiments.evidence_output import new_report, save_report
from experiments.stage175.native.verify import command, pad_modes, require, wrapper


TILE = re.compile(r"^\.logic_tile (\d+) (\d+)\n((?:[01]{54}\n){16})", re.M)


def tiles(text):
    return {(int(x), int(y)): data.splitlines() for x, y, data in TILE.findall(text)}


def positions(asc, raw, clock):
    # Cross-check the decoder's active cells against every LC in the ASC.
    # The 20 configuration bits occupy two consecutive rows of ten bits.
    occupied, registers, carry, exits = set(), [], [], []
    table = {}
    blocks = tiles(asc)
    require(len(blocks) == 960, "incomplete HX8K logic tiles")
    for (x, y), rows in blocks.items():
        for z in range(8):
            seq = rows[2*z][36:46] + rows[2*z+1][36:46]
            if "1" not in seq:
                continue
            pos = (x, y, z)
            occupied.add(pos)
            order = (4, 14, 15, 5, 6, 16, 17, 7, 3, 13, 12, 2, 1, 11, 10, 0)
            table[pos] = "".join(seq[i] for i in order)
            if seq[8] == "1":
                carry.append(pos)
            if seq[9] == "1":
                require(rows[0][0] == "0" and seq[18:] == "00", ("wrong FF mode", pos))
                registers.append(pos)

    def decoded(role, suffix=""):
        return sorted(tuple(map(int, p)) for p in re.findall(
            rf"/\* {role}\s+(\d+)\s+(\d+)\s+(\d+) \*/{suffix}", raw))

    require(sorted(occupied) == decoded("LUT"), ("LC locations", occupied, decoded("LUT")))
    require(sorted(registers) == decoded("FF", r" always")
            == decoded("FF", rf" always @\(posedge pin_{clock}\)"), "register/clock mismatch")
    require(sorted(carry) == decoded("CARRY"), "carry enable mismatch")
    initial = None
    if carry:
        x, y, _ = carry[0]
        require(sorted(carry) == [(x, y, 0), (x, y, 1)], ("unexpected carry chain", carry))
        rows = blocks[x, y]
        require(rows[1][49] == "0", "unexpected inter-tile carry source")
        initial = int(rows[1][50])
        # COUT1 is selected by the five physical I3 mux bits, then LC2
        # forwards it. A carry enable without this output path is not enough.
        require(rows[4][31:35] + rows[5][31] == "01000", "missing carry tap")
        require(table[x, y, 2] == "0000000011111111", "not extracting from I3")
        exits.append((x, y, 2))

    def support(truth):
        return [i for i in range(4)
                if any(truth[k] != truth[k ^ (1 << i)] for k in range(16))]

    return dict(positions=sorted(occupied), registers=sorted(registers),
                address_support=[support(table[p]) for p in sorted(registers)],
                carry=sorted(carry), initial=initial, exits=exits)


def replay(work, asc, pins, failure=None):
    save_report(new_report(work / "decoded.asc"), asc)
    raw = command(work, "icebox_vlog", "-l", "-d", "ct256", "-n", "raw_pads", "decoded.asc")
    save_report(new_report(work / "raw.v"), raw)
    declaration, = re.findall(r"^module raw_pads \(([^)]*)\);", raw, re.M)
    outputs = {"q", "overflow"}
    expected = {pad: "output" if name.split("[")[0] in outputs else "input"
                for name, pad in pins.items()}
    require(sorted(item.strip() for item in declaration.split(",")) ==
            sorted(f"{role} pin_{pad}" for pad, role in expected.items()), "incorrect pad map")
    require(pad_modes(asc, "hx8k", "ct256", expected) == [pins["clk"]], "wrong clock pin")
    result = positions(asc, raw, pins["clk"])
    source = wrapper(raw, "flags", pins, outputs)
    save_report(new_report(work / "chip.v"), source)
    command(work, "yosys", "-qp", "read_verilog chip.v; hierarchy -check -top flags; "
            "proc; check -assert; scc -expect 0")
    shutil.copyfile(Path(__file__).with_name("flags_tb.v"), work / "bench.v")
    command(work, "iverilog", "-g2005", "-s", "bench", "-o", "verify.vvp", "chip.v", "bench.v")
    trace = command(work, "vvp", "-N", "verify.vvp", fail=failure is not None)
    save_report(new_report(work / "trace.log"), trace)
    if failure:
        require(trace.startswith(failure) and "PASS" not in trace, ("wrong first difference", trace))
        result["rejected"] = trace.splitlines()[0]
    else:
        require(trace.splitlines() == ["PASS samples=48"], ("incomplete replay", trace))
        result["samples"] = 48
    return result


def decode(work, image, pins, failure=None):
    work.mkdir()
    shutil.copyfile(image, work / "image.bit")
    command(work, "iceunpack", "image.bit", "recovered.asc")
    asc = (work / "recovered.asc").read_text()
    require(re.findall(r"^\.device (\S+)$", asc, re.M) == ["8k"], "wrong device image")
    return replay(work, asc, pins, failure)


def flip_carry(work, reference, pins, origin):
    """Change just CarryInSet in a disposable copy of the unpacked image."""
    work.mkdir()
    asc = (reference / "recovered.asc").read_text()
    x, y, _ = origin
    tile, = (m for m in TILE.finditer(asc) if (int(m[1]), int(m[2])) == (x, y))
    address = tile.start(3) + 55 + 50
    require(asc[address] == "0", "wrong original carry")
    changed = asc[:address] + "1" + asc[address+1:]
    result = replay(work, changed, pins, "overflow row=0 phase=1 x=5 got=1 expected=0")
    require(result["initial"] == 1, "carry mutation not decoded")
    return result["rejected"]
