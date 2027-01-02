"""Inspect naked files only after both external decoders have checked the designs."""
import os
from pathlib import Path

from experiments.stage175.native.check import PACKAGES
from experiments.stage175.native.layout import ice_bits
from experiments.stage181.native.frames import unpack
from experiments.stage183.physical.native_images import read, require
from experiments.stage191.readback import bits, flip, inspect


def recover(exe, device, path, expected, crc):
    image = path.read_bytes()
    inspect(exe, device, flip(image, crc), "--bit", "0", reject=True)
    info = bits(exe, device, image, expected)
    return dict(image=info, rejected_crc_at=len(image)+crc,
                checked_bits=len(expected),
                ones=sum(bool(value) for value, _ in expected.values()),
                omitted=sum(not sent for _, sent in expected.values()))


def ice(exe, data, root):
    result = {}
    for part, package in PACKAGES.items():
        directory = data/f"{part}-{package}"
        device = read(directory/"device.json")
        path = root/part/"workload/1/native/image.bit"
        values = ice_bits(device, path.read_bytes())
        # Test bank starts and ends, including completely unused banks.
        points = {63, 64, values.index(1), values.rindex(1)}
        for frame in device["recipe"]["frames"]:
            if "source" in frame:
                start, size = frame["source"]
                points.update((start, start + size*8 - 1))
        expected = {bit: (values[bit], True) for bit in sorted(points)}
        obs = recover(exe, directory, path, expected, -5)
        info = obs["image"]
        require(info["packets"] == 15 and info["skipped"] == info["trimmed_bytes"] == 0, (part, info))
        result[part] = obs
    return result


def gatemate(exe, data, root):
    result = {}
    device = data/"ccgm1a1-fbga324"
    for label, name in (("counter", "pulse_count/1"), ("ram", "masked_bank/1"), ("zero", "masked_bank/zero")):
        path = root/name/"image.bit"
        # Use the separate Peppercorn-compatible reader, not device.json,
        # to find transmitted coordinates and bytes remaining after trim.
        packed, memories = unpack(path)
        require(len(memories) == int(label != "counter"), name)
        points = {}
        active, trimmed = 0, 0
        for tile in range(82*66):
            start = tile*112
            interior = 0 < tile % 82 < 81 and 0 < tile // 82 < 65
            # Separate CPE and routing writes share coordinates. The fixed
            # zero prefix of an interior routing packet is not CPE content.
            for begin, end in (((0, 40), (40, 112)) if interior else ((0, 112),)):
                segment = packed[start+begin:start+end].rstrip(b"\0")
                if segment:
                    active += 1
                    trimmed += end-begin-len(segment)
                    last = start+begin+len(segment)-1
                    kind = "logic" if interior and begin == 0 else "route"
                    points.setdefault(kind, (8*last+segment[-1].bit_length()-1, True))
                    if len(segment) < end-begin:
                        points.setdefault("trimmed", (8*(last+1), False))
        require(set(points) == {"route", "logic", "trimmed"}, name)
        # The final status packet includes the optional early-DONE flag.
        expected_packets = 4 + 2*active + bool(packed[-10] & 8) + (7 if memories else 0)
        for block in range(32):
            payload = memories.get((block % 4, block // 4))
            pos = 8*(82*66*112 + 32*27 + block*5120)
            points[f"ram_{block}"] = (pos, payload is not None)
            if payload is not None:
                require(bool(any(payload)) == (label == "ram"), (name, block))
                require(len(payload) == 5120 and payload[0] == (23 if label == "ram" else 0), name)
                for bit in (1, 63, 64, 40959):
                    points[f"active_{bit}"] = (pos+bit, True)
        expected = {bit: (packed[bit//8] >> (bit % 8) & 1, sent) for bit, sent in points.values()}
        # Nine trailing bytes are the execution suffix after the last CRC.
        obs = recover(exe, device, path, expected, -10)
        info = obs["image"]
        require(info["packets"] == expected_packets and info["skipped"] == 21231-expected_packets
                and info["trimmed_bytes"] == trimmed > 0, (name, info, expected_packets, trimmed))
        result[label] = dict(**obs, transmitted_initializers=len(memories))
    return result


def sample(family, builds, root):
    check = ice if family == "ice40" else gatemate
    data = Path(os.environ["DATA_ROOT"])
    reports = {label: check(exe, data, root/label/"evidence/native") for label, exe in builds.items()}
    require(reports["default"] == reports["static-orc"], "different raw image readback")
    return reports
