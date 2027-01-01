"""Compare TD's gate, routed and emitted memory views offline. Never write an image."""
from collections import Counter
import json
from pathlib import Path
import re
import sys

# The offline child sees the audited checksum module but no TD installation.
if not __package__:
    from frames import Difference, check, crc16, crc32


START = 624635  # 154 command bytes + 1259 * 496 frame bytes + 17 gap bytes
BLOCK = 1164    # 2-byte bit count + 4-byte header + 1152 bytes + CRC16 + 4 zeros
BITS = 512 * 18


def expected(case):
    if case == "none":
        return None
    if case == "zero":
        return [0] * 512
    if case in ("sparse", "restore"):
        return [0x1, 0x100] + [0] * 508 + [0x200, 0x20000]
    if case == "dense":
        words = []
        state = 73
        for _ in range(512):
            state = (state * 1664525 + 1013904223) % (1 << 32)
            words.append(state // 16384)
        return words
    k = int(case.removeprefix("bit"))
    return [sum(1 << b for b in range(18) if (18*a+b+1) & (1 << k)) for a in range(512)]


def image(raw, initialized):
    header, delimiter, body = raw.partition(b"\n\n")
    check(delimiter and header.startswith(b"# "), "header")

    def field(key):
        prefix = b"# " + key + b": "
        rows = [row[len(prefix):] for row in header.splitlines() if row.startswith(prefix)]
        check(len(rows) == 1, key.decode())
        return rows[0]

    check(field(b"Architecture") == b"eagle_s20" and field(b"Package") == b"EG4S20NG88"
          and field(b"Design name") == b"init_probe", "identity")
    cursor = 0
    parts = []

    def take(n, name):
        nonlocal cursor
        size = int.from_bytes(body[cursor:cursor+2], "big")
        check(size == 8*n, name + ".length")
        cursor += 2
        parts.append(body[cursor:cursor+n])
        cursor += n
        check(cursor <= len(body), name + ".truncated")
        return parts[-1]

    def checksum(block, name):
        check(crc16(block[:-2]) == int.from_bytes(block[-2:], "big"), name + ".crc")

    def command(op):
        n = 8 if op in (0xf1, 0xf7) else 10
        block = take(n, "command")
        check(block[:4] == bytes((op, 0, 0, n-4)), "command.id")
        checksum(block, "command")
        return block[4:-2]

    pad = b"\xff" * 16
    check(take(16, "start") == pad and take(16, "start") == pad, "preamble")
    check(take(4, "sync") == bytes.fromhex("cc55aa33"), "sync")
    check(command(0xf0) == bytes.fromhex("06014c35"), "id")
    command(0xc2)
    command(0xc3)
    check(command(0xc7) == bytes.fromhex("04eb01e8"), "geometry")
    check(command(0xc8) == (1152).to_bytes(4, "big"), "capacity")
    for op in (0xc1, 0xca, 0xc4):
        command(op)
    check(command(0xf1) == bytes(2), "reset")
    ec = take(4, "ec")
    check(ec == bytes.fromhex("ecf004eb"), "ec")
    frames = []
    for i in range(1259):
        packet = take(494, f"frame.{i}")
        checksum((ec if i == 0 else b"") + packet[:-4], f"frame.{i}")
        check(packet[-4:] == bytes(4), "frame.padding")
        frames.append(packet[:488])
    check(take(15, "gap") == bytes(15) and cursor == START, "gap")

    data = None
    if initialized:
        check(body[cursor+2:cursor+3] == b"\xed", "missing ED")
        packet = take(BLOCK-2, "ED")
        check(packet[1:3] == bytes(2), "ED.type")
        check(packet[3] == 4, "ED.id")
        checksum(packet[:-4], "ED")
        check(packet[-4:] == bytes(4), "ED.padding")
        data = packet[4:-6]
    check(command(0xf7) == bytes(2), "done")
    check(take(16, "end") == pad and take(16, "end") == pad, "end")
    for _ in range(4):
        check(take(1162, "tail") == bytes(1162), "tail")
    check(cursor == len(body) == 629337 + (BLOCK if initialized else 0), "trailing")
    for key, payload in ((b"Bitstream CRC", b"".join(parts)), (b"Transfer CRC", body)):
        digits = field(key)
        check(len(digits) == 32 and not set(digits) - {48, 49}, "crc.format")
        check(int(digits[::-1], 2) == crc32(payload), key.decode())
    return data, b"".join(frames)


def netlist(directory, stage, want, adc):
    area = (directory / (stage + ".area")).read_text()
    check("Model: init_probe Device: EG4S20NG88" in area, stage + ".device")
    counts = {k: int(n) for k, n in re.findall(r"^\s*#(\w+)\s+(\d+)", area, re.M)}
    check(dict(bram9k=1, bram=1, bram32k=0, pll=0, lut=0, reg=0, pad=48).items()
          <= counts.items(), stage + ".counts")
    if stage == "route":
        live = re.findall(r"^\s*(\S+)\s+(INPUT|OUTPUT)\s+P(\d+)\s+(\S+)", area, re.M)
        check(len(live) == 48 and {(p, n) for p, _, n, _ in live} == adc, "pin assignment")
        for name, direction, _, level in live:
            check(level == "LVCMOS33" and (direction == "OUTPUT") == name.startswith("value["),
                  "pin mode")
    text = (directory / (stage + ".v")).read_text()
    check(text.count("EG_PHY_BRAM #(") == 1, stage + ".cell")
    cell = text.partition("EG_PHY_BRAM #(")[2].partition("))")[0]
    check('.MODE("PDPW8K")' in cell and all(f'.DATA_WIDTH_{p}("18")' in cell for p in "AB"),
          stage + ".mode")
    fields = re.findall(r"\.(INITP?)_([0-9A-F]{2})\(256'h([0-9a-fA-F]{64})\)", cell)
    if want is None:
        check(not fields, stage + ".unexpected_init")
        return
    table = {(name, int(i, 16)): int(bits, 16) for name, i, bits in fields}
    check(len(table) == len(fields) == 36, stage + ".init_fields")
    lanes = []
    for q in range(1024):
        data = table["INIT", q//32] >> (8 * (q % 32)) & 255
        upper = table["INITP", q//256] >> (q % 256) & 1
        lanes.append(data + 256*upper)
    words = [lo + 512*hi for lo, hi in zip(lanes[::2], lanes[1::2], strict=True)]
    check(words == want, stage + ".words")


def payload_bits(payload):
    return f"{int.from_bytes(payload, 'big'):09216b}"


def compare(payload, want):
    bits = payload_bits(payload)
    normal = [int(bits[i:i+18], 2) for i in range(0, BITS, 18)]
    grouped = [(n >> 9) | ((n & 511) << 9) for n in normal]
    check(grouped == want, "ED.words")
    return sum(x != y for x, y in zip(normal, want, strict=True))


def verify_labels(labels):
    check(len(labels) == BITS, "count")
    check(0 not in labels, "zero")
    check(all(1 <= x <= BITS for x in labels), "range")
    tally = Counter(labels)
    missing = set(range(1, BITS+1)) - tally.keys()
    duplicates = [k for k, n in tally.items() if n > 1]
    check(not duplicates and not missing, f"duplicate {sorted(duplicates)}, missing {sorted(missing)}")
    for pos, label in enumerate(labels):
        check(label == 9*(pos//9)+9-pos%9, f"order.{pos}")


def reject(reason, operation, *args):
    try:
        operation(*args)
    except Difference as error:
        check(str(error) == reason, f"{reason}: got {error}")
        return reason
    raise Difference("undetected " + reason)


def faults(raw, dense, labels):
    offset = raw.index(b"\n\n") + 2 + START
    bad = raw[:offset] + raw[offset+BLOCK:]
    observed = [reject("missing ED", image, bad, True)]
    for k, name in [(1, "length"), (4, "type"), (5, "id"), (6, "crc"), (1157, "crc"), (1163, "padding")]:
        at = offset + k
        bad = raw[:at] + bytes([raw[at] ^ 1]) + raw[at+1:]
        observed.append(reject("ED." + name, image, bad, True))
    observed.append(reject("ED.words", compare, dense, expected("sparse")))
    for value, reason in [(0, "zero"), (2, "duplicate [2], missing [1]"), (BITS+1, "range")]:
        bad = labels.copy()
        bad[8] = value
        observed.append(reject(reason, verify_labels, bad))
    bad = labels.copy()
    bad[8], bad[9] = bad[9], bad[8]
    observed.append(reject("order.8", verify_labels, bad))
    compare(image(raw, True)[0], expected("sparse"))
    verify_labels(labels)
    return observed


def audit():
    summary = {}
    labels = [0] * BITS
    reference = None
    samples = {}
    for case in ["sparse", "dense", "zero", "none", "missing", "restore", *[f"bit{i:02}" for i in range(14)]]:
        here = Path("/planes" if case.startswith("bit") else "/samples") / case
        text = (here / "td.log").read_text(errors="replace")
        check("Build number = 6.2.3.218141" in text and
              'start command "import_device eagle_s20.db -package EG4S20NG88 -speed NA"' in text
              and 'start command "set_param flow thread 1"' in text and
              'start command "set_param place seed 1"' in text, case + ".tool")
        code = json.loads((here / "sample.json").read_text())["steps"][0]["exit_code"]
        path = here / "td/design.bit"
        if case == "missing":
            check(code == 1 and "SYN-8142 ERROR:" in text and not path.exists(), "missing file")
            summary[case] = {"diagnostic": "SYN-8142"}
            continue
        check(code == 0 and " ERROR:" not in text and "CRITICAL-WARNING:" not in text, case + ".exit")
        warnings = sorted(set(re.findall(r"^([A-Z]+-\d+) WARNING:", text, re.M)))
        adc = set(re.findall(r"^set_pin_assignment \{(.+)\} \{LOCATION=P(\d+); IOSTANDARD=LVCMOS33;\}",
                            (here / "top.adc").read_text(), re.M))
        if reference is None:
            reference = adc
        check(len(adc) == 48 and adc == reference and ("clk","34") in adc, "pins")
        want = expected(case)
        raw = path.read_bytes()
        data, frames = image(raw, want is not None)
        for stage in ("gate", "route"):
            netlist(here / "td", stage, want, adc)
        if case == "sparse":
            baseline = frames
            initial = raw
        equal = frames == baseline
        check(equal or case == "none", case + ".main frames")
        row = dict(warnings=warnings, length=len(raw), same_frames=equal, data_bytes=0)
        if want is not None:
            errors = compare(data, want)
            row.update(data_bytes=len(data), words=len(want), word_msb_errors=errors,
                       ed_checksum=f"{crc16(bytes.fromhex('ed000004')+data):04x}")
            if case.startswith("bit"):
                for pos, b in enumerate(payload_bits(data)):
                    labels[pos] |= int(b) << int(case[3:])
            else:
                samples[case] = data
        summary[case] = row
    check(samples["restore"] == samples["sparse"], "restore")
    verify_labels(labels)
    rejected = faults(initial, samples["dense"], labels)
    return dict(samples=summary, unique_labels=len(set(labels)), range=[min(labels), max(labels)],
                rejected=rejected, recovered=True)


def main():
    import argparse
    import os
    import subprocess
    from ...evidence_output import save_report
    from ..td.__main__ import BOX

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--samples", type=Path, required=True)
    cli.add_argument("--planes", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    args.out.mkdir()
    here = Path(__file__).resolve()
    mounts = ["--ro-bind", args.samples.resolve(), "/samples",
              "--ro-bind", args.planes.resolve(), "/planes",
              "--ro-bind", here, "/reader.py",
              "--ro-bind", here.parent.parent / "td/frames.py", "/frames.py",
              "--ro-bind", "/usr/bin", "/usr/bin", "--ro-bind", "/usr/lib", "/usr/lib",
              "--ro-bind", "/usr/lib64", "/usr/lib64", "--symlink", "usr/bin", "/bin",
              "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--chdir", "/tmp"]
    result = subprocess.run([*BOX, *mounts, "/usr/bin/python3", "-SB", "/reader.py"],
                            env={"PATH": "/usr/bin:/bin"}, stdin=subprocess.DEVNULL,
                            text=True, capture_output=True, timeout=180)
    save_report(args.out / "report.json", result.stdout)
    save_report(args.out / "diagnostics.log", result.stderr)
    print("TD RAM audit exit", result.returncode)
    return result.returncode


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    if __file__ != "/reader.py":
        raise SystemExit("run python3 -B -m experiments.stage197.tdinit.readback")
    print(json.dumps(audit(), indent=2))
