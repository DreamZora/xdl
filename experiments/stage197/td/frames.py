"""Read TD's 36 archived, uncompressed EG4 control images in an offline namespace."""
from collections import Counter
from itertools import combinations, product
import json
from pathlib import Path
import sys

DESIGNS = ("hand_blink", "yadan_blink", "yadan_monitor")
STRATEGIES = ("default", "area", "timing", "runtime")
SEEDS = (1, 7, 41)
CASES = tuple(product(DESIGNS, STRATEGIES, SEEDS))
FRAMES, WIDTH = 1259, 488
PAD = b"\xff" * 16
IMAGE_ID = bytes.fromhex("06014c35")


def checksum(width, polynomial, start):
    """Byte table for non-reflected, non-complemented CRCs."""
    high = 1 << (width - 1)
    mask = 2 * high - 1
    shift = width - 8
    table = []
    for value in range(256):
        word = value << shift
        for _ in range(8):
            word = (word << 1) ^ (polynomial if word & high else 0)
        table.append(word & mask)

    def update(data):
        state = start
        for byte in data:
            state = ((state << 8) & mask) ^ table[(state >> shift) ^ byte]
        return state

    return update


crc16 = checksum(16, 0x8005, 0)
crc32 = checksum(32, 0x04C11DB7, 0xFFFFFFFF)


class Difference(ValueError):
    pass


def check(condition, field):
    if not condition:
        raise Difference(field)


def parse(image, design):
    top = b"yadan_monitor" if design == "yadan_monitor" else b"yadan_blink"
    header, delimiter, body = image.partition(b"\n\n")
    check(delimiter and header.startswith(b"# "), "header")
    entries = header.splitlines()

    def field(key):
        prefix = b"# " + key + b": "
        values = [line[len(prefix):] for line in entries if line.startswith(prefix)]
        check(len(values) == 1, key.decode())
        return values[0]

    check(field(b"Architecture") == b"eagle_s20", "architecture")
    check(field(b"Package") == b"EG4S20NG88", "package")
    check(field(b"Design name") == top, "design")
    cursor = 0
    blocks = []

    def take(size, name):
        nonlocal cursor
        check(cursor + 2 <= len(body), name + ".length")
        bits = int.from_bytes(body[cursor:cursor+2], "big")
        check(bits == size * 8, name + ".length")
        begin = cursor + 2
        cursor = begin + size
        check(cursor <= len(body), name + ".truncated")
        block = body[begin:cursor]
        blocks.append(block)
        return block

    def command(op, expected=None):
        name = f"{op:02x}"
        size = 8 if op in (0xF1, 0xF7) else 10
        block = take(size, name)
        check(block[:2] == bytes([op, 0]), name + ".opcode")
        check(int.from_bytes(block[2:4], "big") == size - 4, name + ".size")
        check(crc16(block[:-2]) == int.from_bytes(block[-2:], "big"), name + ".crc")
        if expected is not None:
            check(block[4:-2] == expected, name + ".value")

    for _ in range(2):
        check(take(16, "start") == PAD, "start")
    check(take(4, "sync") == bytes.fromhex("cc55aa33"), "sync")
    command(0xF0, IMAGE_ID)
    command(0xC2)
    command(0xC3)
    command(0xC7, FRAMES.to_bytes(2, "big") + WIDTH.to_bytes(2, "big"))
    command(0xC8, (1152).to_bytes(4, "big"))
    command(0xC1)
    command(0xCA)
    command(0xC4)
    command(0xF1, bytes(2))
    ec = take(4, "ec")
    check(ec == b"\xec\xf0" + FRAMES.to_bytes(2, "big"), "ec.count")
    frames = []
    for index in range(FRAMES):
        name = f"frame.{index}"
        block = take(WIDTH + 6, name)
        payload = block[:WIDTH]
        covered = ec + payload if index == 0 else payload
        check(crc16(covered) == int.from_bytes(block[WIDTH:WIDTH+2], "big"), name + ".crc")
        check(block[-4:] == bytes(4), name + ".padding")
        frames.append(payload)
    check(take(15, "gap") == bytes(15), "gap")
    command(0xF7, bytes(2))
    for _ in range(2):
        check(take(16, "end") == PAD, "end")
    for i in range(4):
        check(take(1162, f"tail.{i}") == bytes(1162), f"tail.{i}")
    check(cursor == len(body) and len(blocks) == 1280, "trailing")
    expected = 629641 if design == "yadan_monitor" else 629639
    check(len(image) == expected, "file.size")
    for key, data in ((b"Bitstream CRC", b"".join(blocks)), (b"Transfer CRC", body)):
        text = field(key)
        check(len(text) == 32 and not set(text) - {48, 49}, key.decode() + ".format")
        check(crc32(data) == int(text[::-1], 2), key.decode() + ".value")
    return frames


def mutants(raw):
    # Independent offsets from the inventory. Never generate a programming file.
    start = raw.index(b"\n\n") + 2
    first = start + 154
    last = first + (FRAMES - 1) * 496

    def flip(at):
        return raw[:at] + bytes([raw[at] ^ 1]) + raw[at+1:]

    def register(at, value):
        pos = start + at + 2
        data = raw[pos:pos+4] + value
        return raw[:pos] + data + crc16(data).to_bytes(2, "big") + raw[pos+10:]

    yield "f0.value", register(42, bytes.fromhex("0c014c35"))
    yield "c7.value", register(78, FRAMES.to_bytes(2, "big") + (WIDTH - 1).to_bytes(2, "big"))
    yield "c8.crc", flip(start + 90 + 11)
    yield "ec.count", flip(first - 1)
    yield "frame.0.length", flip(first + 1)
    yield "frame.0.crc", flip(first + 2)
    yield "frame.1258.crc", flip(last + 1 + WIDTH)
    yield "frame.1258.padding", flip(last + 495)
    yield "gap", flip(last + 498)
    yield "tail.3.truncated", raw[:-1]
    # Keep the total file length; displace the frame boundary by one byte.
    yield "frame.1.length", raw[:first+496] + b"\x00" + raw[first+496:-1]
    for key in ("Bitstream CRC", "Transfer CRC"):
        prefix = f"# {key}: ".encode()
        yield key + ".value", flip(raw.index(prefix) + len(prefix))


def compare(samples):
    """Count changes only in the main payload; exclude header, CRC and padding."""
    groups = {}
    for axis, name in enumerate(("design", "strategy", "seed")):
        pairs = []
        for a, b in combinations(samples, 2):
            if a[:axis]+a[axis+1:] != b[:axis]+b[axis+1:]:
                continue
            changed = [int.from_bytes(left, "big") ^ int.from_bytes(right, "big")
                       for left, right in zip(samples[a], samples[b], strict=True) if left != right]
            pairs.append(dict(a=a, b=b, frames=len(changed), bits=sum(n.bit_count() for n in changed)))
        groups[name] = pairs
    return groups


def audit():
    check(crc16(b"123456789") == 0xFEE8 and crc32(b"123456789") == 0x0376E6E7, "CRC control")
    samples, rejected, failures = {}, Counter(), {}
    for case in CASES:
        design, strategy, seed = case
        name = f"{design}-{strategy}-{seed}"
        raw = Path("/cases", name).read_bytes()
        try:
            frames = parse(raw, design)
            # One full negative set per design. All 36 untouched files are checked.
            if strategy == "default" and seed == 1:
                for reason, damaged in mutants(raw):
                    try:
                        parse(damaged, design)
                    except Difference as error:
                        check(str(error) == reason, f"{reason}: instead rejected {error}")
                        rejected[reason] += 1
                    else:
                        raise Difference(f"accepted {reason}")
                check(parse(raw, design) == frames, "recovery")
            samples[case] = frames
        except Difference as error:
            failures[name] = str(error)
    report = dict(status="failed" if failures else "ok", python=sys.version.split()[0],
                  accepted=len(samples), failures=failures, rejected=rejected,
                  frames=len(samples)*FRAMES, deltas=compare(samples) if not failures else {})
    print(json.dumps(report, indent=2))
    return int(bool(failures))


def main():
    import argparse
    import os
    import subprocess
    from ...evidence_output import save_report
    from .__main__ import BOX

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    args.out.mkdir()
    mounts = []
    for design, strategy, seed in CASES:
        source = args.samples / design / f"{strategy}-{seed}" / "td/design.bit"
        if source.is_symlink() or not source.is_file():
            parser.error(f"missing regular file: {source}")
        mounts += ["--ro-bind", source.resolve(), f"/cases/{design}-{strategy}-{seed}"]
    # Only the interpreter, its standard library and the required ELF libraries.
    python = Path("/usr/bin/python3").resolve(strict=True)
    library = Path("/usr/lib") / python.name
    for path in (python, library, Path(__file__).resolve(), Path("/lib64/ld-linux-x86-64.so.2")):
        mounts += ["--ro-bind", path, "/frames.py" if path == Path(__file__).resolve() else path]
    for name in ("libc.so.6", "libm.so.6", "libz.so.1", "libexpat.so.1"):
        path = Path("/usr/lib/x86_64-linux-gnu") / name
        mounts += ["--ro-bind", path, path]
    mounts += ["--symlink", "usr/lib", "/lib", "--chdir", "/tmp"]
    result = subprocess.run([*BOX, *mounts, python, "-ISB", "/frames.py"],
                            env={"PATH": "/usr/bin:/bin"}, stdin=subprocess.DEVNULL,
                            text=True, capture_output=True, timeout=180)
    save_report(args.out / "audit.json", result.stdout)
    save_report(args.out / "diagnostics.log", result.stderr)
    print("TD frame audit exit:", result.returncode)
    return result.returncode


if __name__ == "__main__":
    if __package__:
        raise SystemExit(main())
    if __file__ != "/frames.py":
        raise SystemExit("run python3 -B -m experiments.stage197.td.frames")
    raise SystemExit(audit())
