"""Small fault fixtures with distinct source, target and guard bytes."""
from . import BASE, SIZE, copy
from .effects import Stop, check, check_plan

IMAGE = bytes((73*i + 17*(i >> 8) + 7) % 256 for i in range(SIZE))
SRC, DST, LENGTH = BASE+0xffc, BASE+0x2ff8, 27
COMMAND = SRC, DST, LENGTH
CHUNKS = [(SRC, DST, 4), (SRC+4, DST+4, 4), (SRC+8, DST+8, 16), (SRC+24, DST+24, 3)]


def words(src, dst, length, image=IMAGE):
    """Feed complete input words, including nonzero unselected tail lanes."""
    records = []
    for i in range(0, length, 4):
        word = int.from_bytes(image[src-BASE+i:src-BASE+i+4], "little")
        mask = (1, 3, 7, 15)[min(4, length-i)-1]
        records.append((dst+i, word, mask))
    return records


def prefix(length):
    return copy(IMAGE, SRC, DST, length) if length else IMAGE


def faults():
    """Yield named one-change probes. No candidate hardware or channel trace."""
    pieces = CHUNKS
    records = words(*COMMAND)
    final = prefix(LENGTH)
    yield "cross_src", check_plan, (*COMMAND, [(SRC, DST, 8), *pieces[2:]]), {}
    yield "cross_dst", check_plan, (*COMMAND, [pieces[0], (SRC+4, DST+4, 16)]), {}
    yield "short", check_plan, (*COMMAND, [*pieces[:2], (SRC+8, DST+8, 8)]), {}

    def wrong_write(name, i, **changes):
        address, data, mask = records[i]
        bad = records.copy()
        bad[i] = (changes.get("address", address), changes.get("data", data), changes.get("mask", mask))
        return name, check, (IMAGE, *COMMAND, bad, final), {}

    yield wrong_write("duplicate", 1, address=DST)
    yield wrong_write("missing_lane", -1, mask=3)
    yield wrong_write("tail_overwrite", -1, mask=15)
    yield wrong_write("wrong_data", 3, data=records[3][1] ^ 0x10000)
    yield "lost_last", check, (IMAGE, *COMMAND, records[:-1], final), {}
    for name, addr in (("source_damage", SRC), ("left_guard", DST-1), ("right_guard", DST+LENGTH),
                       ("omitted_byte", DST+LENGTH-1)):
        changed = bytearray(final)
        changed[addr-BASE] ^= 1
        yield name, check, (IMAGE, *COMMAND, records, bytes(changed)), {}
    for name, stop, applied, actual in (
        ("undrained", Stop("read_error", 2, 3), 2, 8),
        ("failed_read_written", Stop("read_error", 2, 4), 3, 12),
        ("write_after_error", Stop("write_error", 2, 4), 7, 27),
        ("reset_before_acceptance", Stop("reset", 2, 1), 4, 16),
        ("rolled_back", Stop("reset", 2, 2), 4, 8),
    ):
        yield name, check, (IMAGE, *COMMAND, records[:applied], prefix(actual)), {"stop": stop}


def first_errors():
    observed = {}
    for name, call, args, options in faults():
        try:
            call(*args, **options)
        except ValueError as exc:
            observed[name] = str(exc)
        else:
            raise ValueError(f"{name}: mutation missed")
    return observed
