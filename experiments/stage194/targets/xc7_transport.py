"""Validate the raw packet stream against the independently decoded FDRI images."""
import argparse
from functools import lru_cache
from pathlib import Path
import struct
import subprocess

from experiments.stage196.harness import Kit, PACK, SOURCE, emit
from . import xc7_combined as existing
from .common import check

PART = Path(__file__).with_name("xc7-transport")
# No START. This control exists only for X-Ray packet readback.
PRE = (0xaa995566, 0x20000000, 0x30008001, 7, 0x20000000, 0x20000000,
       0x30018001, 0x0362d093, 0x30002001, 0, 0x30008001, 1, 0x20000000,
       0x30004000, 0x50000000 | (5408+12)*101)
END = (0x30008001, 13, 0x20000000, 0x20000000)
HEADER = struct.pack(">15I", *PRE)
PAYLOAD = 2189680


def advance(remainder):
    for _ in range(37):
        remainder = (remainder >> 1) ^ (0x82f63b78 if remainder & 1 else 0)
    return remainder


# Precompute the effect of each input byte by linearity. Unlike the Rust
# streaming implementation, these are five independent 37-bit reductions.
COEFFICIENTS = tuple(tuple(advance(byte << shift) for byte in range(256)) for shift in range(0, 40, 8))


@lru_cache(maxsize=3)
def checksum(data):
    lo, mid1, mid2, hi, tag = COEFFICIENTS
    state = 0
    for register, value in [(12, 0x0362d093), (1, 0), (4, 1)]:
        state = advance((register << 32) | (state ^ value))
    for word, in struct.iter_unpack(">I", data):
        v = state ^ word
        state = lo[v & 255] ^ mid1[(v >> 8) & 255] ^ mid2[(v >> 16) & 255] ^ hi[v >> 24] ^ tag[2]
    return state


def parse(image):
    check("transmitted bytes", len(image), len(HEADER)+PAYLOAD+24)
    check("sync, registers and count", struct.unpack_from(">15I", image), PRE)
    payload = image[len(HEADER):len(HEADER)+PAYLOAD]
    head, code, *end = struct.unpack_from(">6I", image, len(HEADER)+PAYLOAD)
    check("CRC write", head, 0x30000001)
    check("tagged CRC", code, checksum(payload))
    check("DESYNC and idle", tuple(end), END)
    return payload, code


def inspect(kit, packed, label, image, *, bad=None):
    inputs = {PACK: packed, "transfer.bin": bytes(image)}
    return kit.command(kit.out / ("inspect-"+label), inputs, "device", "inspect", "data",
                       "--image", "transfer.bin", "--bit", "9526655", "--bit", "9523436",
                       reject=["E_DEVICE_INSPECT", bad] if bad else [])


def controls(kit, packed, raw):
    rejected = {}
    for name, index in [("id", 31), ("count", 59), ("ecc", 60+203),
                        ("crc", len(raw)-17), ("end", len(raw)-9)]:
        altered = bytearray(raw)
        altered[index] ^= 1
        text = ("invalid or truncated frame" if name == "end" else "invalid check field at byte")
        rejected[name] = inspect(kit, packed, name, altered, bad=text)
    rejected["short"] = inspect(kit, packed, "short", raw[:-4], bad="invalid or truncated frame")
    # Reordering valid ECC words can preserve framing once CRC is recomputed.
    first = len(HEADER)+1196854-206
    swapped = bytearray(raw)
    swapped[first:first+808] = raw[first+404:first+808]+raw[first:first+404]
    struct.pack_into(">I", swapped, len(HEADER)+PAYLOAD+4, checksum(bytes(swapped[len(HEADER):-24])))
    parse(bytes(swapped))
    rows = inspect(kit, packed, "swapped", swapped)["matches"]
    check("changed rows with valid CRC", [r["value"] for r in rows], [True, False])
    return rejected


def exercise(kit, report):
    receipt = report["compile"] = kit.command(kit.out / "pack", {SOURCE: (PART/"device.toml").read_bytes()},
                                              "device", "compile", "data", "--out", "out")
    packed = (kit.out/"pack/work/out/device.pir.json").read_bytes()
    source = kit.out.parent / "xc7-combined"
    original = {}
    deliveries = report["deliveries"] = []
    for phase in ("base", "edit", "mixed", "restore"):
        for design, key, value in ((existing.local, "CODE", 9 if phase == "edit" else 8),
                                   (existing.link, "SOUTH_OK", 41 if phase == "edit" else 9),
                                   (existing.ram, None, None)):
            if phase == "mixed" and key is not None:
                continue
            label = phase+"-"+Path(design.TOP).stem
            rows = None
            if key is None:
                rows = [int(x, 16) for x in (design.HERE / "sparse.hex").read_text().splitlines()]
                if phase == "edit":
                    rows[-1] = 0x10000
                args = ("--image", "DATA=rows.hex")
            else:
                args = ("-P", f"{key}={value}")
            files, _ = existing.deliver(kit, receipt, packed, label, design, args, rows=rows,
                                        mixed=(phase == "mixed"))
            image = files["image.bit"]
            payload, code = parse(image)
            for name in ("image.bit", "layout.json", "circuit.json"):
                expected = (source / label / "work/out" / name).read_bytes()
                check(label+" "+name, (payload if name == "image.bit" else files[name]) == expected, True)
            if phase == "base":
                original[design] = image
            if phase == "restore":
                check(label+" rollback", image == original[design], True)
            if label == "base-key_filter":
                report["rejected"] = controls(kit, packed, image)
            if design == existing.local:
                native = inspect(kit, packed, label, image)
                check("truth and transmission", [(m["value"],m["sent"]) for m in native["matches"]],
                      [(value != 8,True),(value != 9,True)])
            deliveries.append(dict(label=label, bytes=len(image), crc32c=f"{code:08x}"))
    report.update(status="pass", hardware="not_run", start_command=False, fdri_words=547420)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xumi", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    report = dict(revision=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                  status="failed")
    try:
        exercise(Kit(args.xumi, args.out, "interpreter"), report)
    except Exception as exc:
        report["failure"] = str(exc)
        raise
    finally:
        emit(args.out / "report.json", report)


if __name__ == "__main__":
    main()
