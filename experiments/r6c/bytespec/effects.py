"""Check a proposed burst sequence and independently observed physical writes."""
from dataclasses import dataclass
from itertools import zip_longest

from . import BASE, PAGE, _image, _require, copy


@dataclass(frozen=True)
class Stop:
    """A zero-based failing burst, and beats accepted within that burst.

    read_error counts R beats, including those drained after the fault.
    write_error and reset count W beats. Only applied writes reach the log.
    """
    cause: str
    burst: int
    beats: int


def _chunks(src, dst, length):
    """Walk bus words and close a group when the next word must start anew."""
    start = 0
    for offset in range(4, length, 4):
        if (offset-start == 16 or (src+offset) % PAGE == 0 or (dst+offset) % PAGE == 0):
            yield src+start, dst+start, offset-start
            start = offset
    yield src+start, dst+start, length-start


def check_plan(src, dst, length, observed):
    _require(src, dst, length)
    missing = object()
    for i, (want, got) in enumerate(zip_longest(_chunks(src, dst, length), observed,
                                                fillvalue=missing)):
        if want is missing:
            raise ValueError(f"burst {i}: extra burst {got!r}")
        if got is missing:
            raise ValueError(f"burst {i}: missing {want!r}")
        if (not isinstance(got, (list, tuple)) or any(type(n) is not int for n in got)
                or tuple(got) != want):
            raise ValueError(f"burst {i}: expected {want!r}, observed {got!r}")


def _limits(src, dst, length, stop):
    """Return required and permitted write lengths as byte offsets from dst."""
    if stop is None:
        return length, length
    chunks = list(_chunks(src, dst, length))
    if type(stop.burst) is not int or not 0 <= stop.burst < len(chunks):
        raise ValueError(f"invalid stopping burst {stop.burst!r}")
    _, addr, size = chunks[stop.burst]
    count = (size+3)//4
    if type(stop.beats) is not int or not 0 <= stop.beats <= count:
        raise ValueError(f"burst {stop.burst}: invalid beat count {stop.beats!r}")
    prefix = addr-dst
    if stop.cause == "reset":
        return prefix, prefix+min(size, stop.beats*4)
    if stop.cause not in ("read_error", "write_error"):
        raise ValueError(f"unknown stop cause {stop.cause!r}")
    if stop.beats != count:
        raise ValueError(f"burst {stop.burst}: {stop.cause} after {stop.beats}/{count} beats")
    return prefix, prefix if stop.cause == "read_error" else prefix+size


def recover(image, src, dst, length, writes, *, stop=None):
    """Validate (absolute address, 32-bit data, applied lane mask) in order."""
    _require(src, dst, length)
    _image(image)
    required, permitted = _limits(src, dst, length, stop)
    result = bytearray(image)
    cursor = dst
    for record, (addr, word, mask) in enumerate(writes, 1):
        if type(addr) is not int or addr % 4:
            raise ValueError(f"write {record}: invalid word address {addr!r}")
        label = f"write {record} at {addr:#x}"
        if not dst <= addr < dst+permitted:
            raise ValueError(f"{label}: outside permitted destination")
        if addr < cursor:
            raise ValueError(f"{label}: repeated or reversed write")
        if cursor < dst+required and addr != cursor:
            raise ValueError(f"{label}: missing write at {cursor:#x}")
        if type(word) is not int or not 0 <= word < 1 << 32:
            raise ValueError(f"{label}: invalid word {word!r}")
        allowed = (1 << min(4, dst+permitted-addr)) - 1
        if (type(mask) is not int or mask <= 0 or mask & ~allowed
                or (addr < dst+required and mask != allowed)):
            raise ValueError(f"{label}: invalid applied mask {mask!r} for lanes {allowed:#x}")
        for lane, byte in enumerate(word.to_bytes(4, "little")):
            if mask & (1 << lane):
                want = image[src-BASE+addr-dst+lane]
                if byte != want:
                    raise ValueError(f"{label} lane {lane}: expected {want:#04x}, got {byte:#04x}")
                result[addr-BASE+lane] = byte
        cursor = addr+4
    if cursor < dst+required:
        raise ValueError(f"missing write at {cursor:#x}")
    return bytes(result)


def check(image, src, dst, length, writes, final, *, stop=None):
    """Check the entire window, including every byte outside the destination."""
    expected = recover(image, src, dst, length, writes, stop=stop)
    if stop is None and expected != copy(image, src, dst, length):
        raise ValueError("successful write reconstruction differs from byte copy")
    _image(final)
    if expected != final:
        offset = next(i for i, pair in enumerate(zip(expected, final)) if pair[0] != pair[1])
        addr = BASE+offset
        region = "destination" if dst <= addr < dst+length else "guard"
        raise ValueError(f"{region} byte {addr:#x}: expected {expected[offset]:#04x}, got {final[offset]:#04x}")
