"""Trigger-relative acquisition window on a circular sample buffer."""

import struct

INPUTS = {"descriptor": 16, "trigger_tick": 11}
OUTPUTS = {
    "offset_ticks": 11,
    "width_ticks": 11,
    "open_tick": 11,
    "close_tick": 11,
    "enabled": 1,
}


def expected(descriptor, trigger_tick):
    delta, count = struct.unpack(">bB", descriptor.to_bytes(2, "big"))
    first = trigger_tick + delta
    return {
        "offset_ticks": delta % 2048,
        "width_ticks": count,
        "open_tick": first % 2048,
        "close_tick": (first + count) % 2048,
        "enabled": int(count > 0),
    }


def vectors():
    boundaries = (0, 1, 2, 126, 127, 128, 129, 254, 255)
    for tick in (0, 1, 127, 128, 1793, 1921, 2046, 2047):
        for high in boundaries:
            for low in boundaries:
                inputs = {"descriptor": high * 256 + low, "trigger_tick": tick}
                yield inputs, expected(**inputs)
    for high in range(256):
        inputs = {"descriptor": high * 256 + (255 - high), "trigger_tick": 1024}
        yield inputs, expected(**inputs)
