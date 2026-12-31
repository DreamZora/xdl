"""Reconstruct input windows and compare two N5 traces with the software result."""
import argparse
from collections import deque
from hashlib import sha256
import json
from pathlib import Path
import re
from struct import unpack_from
from zlib import crc32

from .. import REV, CASE, SOURCES
from . import (FEATURE_BASE, FEATURE_SIZE, WEIGHT_BASE, WEIGHT_SIZE, OUTPUT_BASE, OUTPUT_SIZE,
               conv, feature_offset, output_offset, stages)

EXPECTED = 0x3d870ff3


def load_dat(file, size):
    text = file.read_bytes()
    if sha256(text).hexdigest() != SOURCES[file.name]:
        raise ValueError(f"unpinned input {file.name}")
    image = bytearray(size)
    written = set()
    for line in text.decode().splitlines():
        if line in ("{", "}"):
            continue
        item = re.fullmatch(r"\{offset:0x([0-9a-fA-F]+), size:4, payload:([^}]+)\} ,?", line.strip())
        if not item:
            raise ValueError(f"bad data line: {file.name}")
        offset = int(item[1], 16)
        word = bytes(int(token, 16) for token in item[2].split())
        if offset % 4 or offset+4 > size or len(word) != 4 or offset in written:
            raise ValueError(f"{file.name} at {offset:#x}")
        written.add(offset)
        image[offset:offset+4] = word
    return bytes(image)


def inputs(root):
    test = root/("hw-"+REV)/"verif/tests/trace_tests/nv_small"/CASE
    cfg = test/(CASE+".cfg")
    if sha256(cfg.read_bytes()).hexdigest() != SOURCES[cfg.name]:
        raise ValueError("unpinned configuration")
    f = load_dat(test/(CASE+"_dt.dat"), FEATURE_SIZE)
    w = load_dat(test/(CASE+"_wt.dat"), WEIGHT_SIZE)
    trace = (root/"trace/trace.bin").read_bytes()
    cursor = 0
    for addr, data in ((FEATURE_BASE, bytes(FEATURE_SIZE)), (FEATURE_BASE, f[:0xeb40]),
                       (WEIGHT_BASE, bytes(WEIGHT_SIZE)), (WEIGHT_BASE, w[:0x8648]),
                       (OUTPUT_BASE, bytes(OUTPUT_SIZE))):
        hdr = unpack_from("<BII", trace, cursor)
        cursor += 9
        if hdr != (5, addr, len(data)) or data != trace[cursor:cursor+len(data)]:
            raise ValueError(f"trace.bin differs from .dat at {addr:#x}")
        cursor += len(data)
    return f, w


def bus(log, features, weights, expected):
    reads = {FEATURE_BASE+feature_offset(y, x, c): 8
             for c in range(0, 55, 8) for y in range(33) for x in range(24)}
    reads.update({WEIGHT_BASE+i: 9 for i in range(0, WEIGHT_SIZE, 8)})
    writes = {OUTPUT_BASE+output_offset(y, x, k)
              for k in range(0, 25, 8) for y in range(12) for x in range(7)}
    nreads, nwrites = len(reads), len(writes)
    read_queue, write_queue = deque(), deque()
    out = bytearray(OUTPUT_SIZE)
    with log.open("rb") as lines:
        for line in lines:
            if b"DBB:" not in line:
                continue
            tick = int(line.split(b")", 1)[0][1:])
            event = line.split(b"DBB: ", 1)[1].split()
            if event[:2] == [b"read", b"request"]:
                addr, burst, port = int(event[5], 16), int(event[7]), int(event[9])
                if burst or reads.pop(addr, None) != port:
                    raise ValueError(f"read request tick {tick} at {addr:#x}")
                read_queue.append((addr, port))
            elif event[:2] == [b"read", b"push:"]:
                addr, port = read_queue.popleft()
                data, off = ((features, addr-FEATURE_BASE) if port == 8 else
                             (weights, addr-WEIGHT_BASE))
                if (int(event[3][:-1]) != port or
                        int(event[5], 16).to_bytes(8, "little") != data[off:off+8]):
                    raise ValueError(f"read response tick {tick} at {addr:#x}")
            elif event[:2] == [b"write", b"request"]:
                addr = int(event[5], 16)
                if addr not in writes or int(event[7]) != 1:
                    raise ValueError(f"write request tick {tick} at {addr:#x}")
                writes.remove(addr)
                write_queue.append(addr-OUTPUT_BASE)
            elif event[:2] == [b"write", b"data"]:
                off = write_queue.popleft()
                out[off:off+8] = int(event[4][1:-4], 16).to_bytes(8, "little")
    if writes or reads or read_queue or write_queue:
        raise ValueError(f"incomplete memory trace: {log.name}")
    diff = [i for i, (a, b) in enumerate(zip(out, expected, strict=True)) if a != b]
    first = None
    if diff:
        off = diff[0]
        first = dict(address=hex(OUTPUT_BASE+off), expected=expected[off], actual=out[off])
    return dict(reads=nreads, writes=nwrites, crc=f"{crc32(out):08x}", mismatches=len(diff),
                first=first, sha256=sha256(out).hexdigest())


def check(root, *, joined=False):
    features, weights = inputs(root)
    expected = conv(features, weights)
    if crc32(expected) != EXPECTED:
        raise ValueError("software result disagrees with the upstream criterion")
    report = dict(sha256=sha256(expected).hexdigest(), crc=f"{EXPECTED:08x}", logs={})
    names = ("obs", "fpga", "joined", "fpga_joined") if joined else ("obs", "fpga")
    for name in names:
        file = root/(name+".log")
        transfers = bus(file, features, weights, expected)
        pipeline = stages(file, features, weights)
        if name.startswith("fpga"):
            if transfers["mismatches"] or pipeline["first_cacc"] or pipeline["final_mismatches"]:
                raise ValueError(f"FPGA model disagrees: {transfers} {pipeline}")
        elif ((transfers["crc"], transfers["mismatches"], pipeline["first_cacc"]) !=
              ("532dc722", 939, dict(tick=56904, lane=0, signal="in_op", y=1, x=0, k=0,
                                     expected=-16851, actual=13979))):
            raise ValueError(f"original failure changed: {transfers} {pipeline}")
        report["logs"][name] = dict(transfers=transfers, stages=pipeline)
    if joined:
        for label, updated in (("obs", "joined"), ("fpga", "fpga_joined")):
            if report["logs"][label] != report["logs"][updated]:
                raise ValueError(f"replacing blocks changed measurements for {label}")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("target/n5"))
    parser.add_argument("--json", type=Path)
    parser.add_argument("--joined", action="store_true", help="also inspect both Xumi substitution runs")
    args = parser.parse_args()
    result = check(args.root, joined=args.joined)
    text = json.dumps(result, sort_keys=True, indent=2)+"\n"
    if args.json:
        args.json.write_text(text)
    print(text, end="")


if __name__ == "__main__":
    main()
