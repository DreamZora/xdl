"""Independent byte-addressed reference for a single non-overlapping DMA copy."""

BASE = 0x80004000
SIZE = 16384
PAGE = 4096
MAX_LENGTH = 4096


def valid(src: int, dst: int, length: int) -> bool:
    """Validate before truncating any address, length or endpoint arithmetic."""
    if not all(type(n) is int for n in (src, dst, length)) or not 1 <= length <= MAX_LENGTH:
        return False
    for addr in (src, dst):
        if addr % 4 or addr < BASE or addr + length > BASE + SIZE:
            return False
    return src + length <= dst or dst + length <= src


def _require(src, dst, length):
    if not valid(src, dst, length):
        raise ValueError(f"invalid DMA range src={src!r} dst={dst!r} length={length!r}")


def plan(src: int, dst: int, length: int) -> list[tuple[int, int, int]]:
    """Return absolute read and write addresses and useful bytes per INCR burst."""
    _require(src, dst, length)
    chunks = []
    while length:
        count = min(length, 16, PAGE - src % PAGE, PAGE - dst % PAGE)
        chunks.append((src, dst, count))
        src += count
        dst += count
        length -= count
    return chunks


def _image(image):
    if not isinstance(image, bytes) or len(image) != SIZE:
        raise ValueError(f"expected a {SIZE}-byte image")


def copy(image: bytes, src: int, dst: int, length: int) -> bytes:
    """Whole-window software result, independent of beat order and segmentation."""
    _require(src, dst, length)
    _image(image)
    source, target = src-BASE, dst-BASE
    return image[:target] + image[source:source+length] + image[target+length:]
