"""Recover data from a single emitted initialization block, not an FPGA file."""
from pathlib import Path

from ..transport import check, local


HERE = Path(__file__).resolve().parent
PATTERN = "start=0, repeat=[8,7,6,5,4,3,2,1,0]"
OBSERVED = "795c 931c 1b26 2a99 adf5 555b ac8f ad81 fbb1 6b87 98f4 f1a6 3d50 6102"


def decode(image):
    check(len(image) == 1164 and image[:6] == bytes.fromhex("2450 ed000004"), "ED envelope")
    check(image[-4:] == bytes(4), "ED padding")
    check(local(image[2:-6]) == image[-6:-4], "ED CRC")
    # Read 1024 successive nine-bit values, high bit first. Each address
    # consumes the low half before the high half, with no inter-word padding.
    stream = "".join(f"{b:08b}" for b in image[6:-6])
    return [int(stream[i+9:i+18] + stream[i:i+9], 2) for i in range(0, len(stream), 18)]


def exercise(deliver):
    card = (HERE / "device.toml").read_text()
    source = (HERE / "initial.xum").read_text()
    pins = (HERE / "pins.json").read_text()
    crc_words = {}

    def send(name, rows, *, part=card, error=None):
        return deliver("row-" + name, source="initial.xum", design=source, pins=pins,
                       device=part, words=rows, error=error)

    def verify(name, rows, crc):
        image = send(name, rows)
        check(decode(image) == rows, f"{name}: address or bit order")
        crc_words[name] = image[-6:-4].hex()
        check(crc_words[name] == crc, f"{name}: differs from TD control {crc}")
        return image

    sparse = [1, 256] + [0] * 508 + [512, 131072]
    reference = verify("sparse", sparse, "af32")
    state = 73
    dense = []
    for _ in range(512):
        state = (1664525 * state + 1013904223) & 0xffffffff
        dense.append(state >> 14)
    verify("dense", dense, "b981")
    verify("zero", [0] * 512, "4db0")

    tags = [0] * 9216
    for k, crc in enumerate(OBSERVED.split()):
        rows = [sum((((i+1) >> k) & 1) << (i % 18) for i in range(base, base+18))
                for base in range(0, 9216, 18)]
        frame = verify(f"bit{k:02}", rows, crc)
        for address, word in enumerate(decode(frame)):
            for bit in range(18):
                tags[address*18+bit] |= ((word >> bit) & 1) << k
    check(tags == list(range(1, 9217)), "missing, duplicate or misplaced label")

    for i, mask in ((6, 128), (1157, 1)):
        broken = bytearray(reference)
        broken[i] ^= mask
        try:
            decode(broken)
        except ValueError as exc:
            check(str(exc) == "ED CRC", str(exc))
        else:
            raise ValueError(f"missed ED corruption in byte {i}")
    wrong = send("linear", sparse, part=card.replace(PATTERN, "start=0"))
    check(decode(wrong) != sparse, "valid CRC with wrong initial contents escaped replay")
    axes = "start=0, axes=[{offsets=[2,1,0]},{offsets=[6,3,0]},{count=1024,stride=9}]"
    projected = send("grid", dense, part=card.replace(PATTERN, axes))
    check(decode(projected) == dense and projected[-6:-4].hex() == "b981", "init.axes projection")
    swapped = axes.replace("[6,3,0]", "[0,3,6]").replace("[2,1,0]", "[0,1,2]")
    bad = send("wrong-grid", dense, part=card.replace(PATTERN, swapped))
    check(decode(bad) != dense, "logical lane order not checked")
    rejected = {
        "group size 0": "start=0, repeat=[]",
        "duplicate offset 1": "start=0, repeat=[1,1]",
        "outside group": "start=0, repeat=[2,0]",
        "group size 5": "start=0, repeat=[0,1,2,3,4]",
        "requires start": "offsets=[0], repeat=[0]",
        "offset overflow": "start=4294967295, repeat=[0]",
        "init.axes: duplicate offset": axes.replace("stride=9", "stride=8"),
    }
    for reason, declaration in rejected.items():
        send("restore", sparse, part=card.replace(PATTERN, declaration), error=reason)
    deliver("row-restore", source="initial.xum", design=source.replace(" init DATA", ""),
            pins=pins, device=card, error="uninitialized bits")
    check(verify("restore", sparse, "af32") == reference, "different ED block on restore")
    return dict(labels=len(tags), bytes=len(reference), crc=crc_words, rejected=list(rejected),
                axes=dict(crc=projected[-6:-4].hex(), words=len(dense), wrong_order="detected"),
                missing_initial="rejected", valid_but_wrong="detected", restored=True)
