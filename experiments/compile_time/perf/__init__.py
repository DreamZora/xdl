"""Old and new spellings of a shared four-shape register array."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOP, LEAF = "array.xdl", "slot.xdl"


def vectors(n, mode):
    """Round by counting complete groups and any nonempty tail, then update each byte."""
    tags = bytearray(64)
    steps = []
    for i in range(16):
        pins = dict(enable=int(i % 4 != 2), data=(i * 43 + 253) % 256, rst=int(i in (0, 7, 10)))
        row = dict(inputs=pins)
        if i:
            row["before"] = dict(tags=int.from_bytes(tags, "little"))
        if pins["rst"]:
            tags = bytearray(64)
        elif pins["enable"]:
            for lane in range(64):
                groups, rem = divmod(n + lane % 4, 4)
                extra = int(mode == "up" and rem != 0)
                tags[lane] = (pins["data"] + lane + groups + extra) % 256
        row["expect"] = dict(tags=int.from_bytes(tags, "little"))
        steps.append(row)
    return steps
