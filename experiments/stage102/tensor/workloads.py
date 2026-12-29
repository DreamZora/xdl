"""Signed outer-product streams and independent references for the three frozen jobs."""
from pathlib import Path
from random import Random
from zlib import crc32

from ...n5 import reference
from ...n5.reference.__main__ import inputs


N5 = Path(__file__).resolve().parents[3] / "target" / "n5"


def _patches(features):
    # Strip row padding first. Each of seven planes contributes eight bytes
    # per pixel except the last, whose eighth byte is not a channel.
    data = memoryview(features).cast("b")
    pixels = [[[] for _ in range(24)] for _ in range(33)]
    for plane in range(7):
        for y, row in enumerate(pixels):
            start = plane * 0x21c0 + y * 256  # CDMA surface stride includes a 192-byte gap.
            for x, pixel in enumerate(row):
                first = start + x * 8
                pixel.extend(data[first:first + (7 if plane == 6 else 8)])

    padded = [123] * 55
    patches = []
    for cy in range(0, 34, 3):
        for cx in range(0, 25, 4):
            patch = []
            for y in range(cy - 2, cy + 3):
                for x in range(cx - 2, cx + 3):
                    patch.extend(pixels[y][x] if 0 <= y < 33 and 0 <= x < 24 else padded)
            patches.append(patch)
    return patches


def _kernels(weights):
    # Walk the compact stream in file order, without the oracle's offset formula.
    data = iter(memoryview(weights).cast("b")[:25 * 55 * 25])
    matrix = [[0] * 25 for _ in range(1375)]
    for out_base in range(0, 25, 8):
        for in_base in range(0, 55, 8):
            for pos in range(25):
                for out in range(out_base, min(out_base + 8, 25)):
                    for channel in range(in_base, min(in_base + 8, 55)):
                        matrix[pos * 55 + channel][out] = next(data)
    return matrix


def load(m, k, n):
    """Return A[M][K], B[K][N] and the signed full-precision result[M][N]."""
    if (m, k, n) == (84, 1375, 25):
        features, weights = inputs(N5)
        expected = [[0] * n for _ in range(m)]
        for y, x, channel, total in reference.accumulators(features, weights):
            expected[7 * y + x][channel] = total
        return _patches(features), _kernels(weights), expected

    if (m, k, n) not in ((11, 23, 13), (19, 31, 17)):
        raise ValueError(f"unregistered tensor workload: {m}x{k}x{n}")
    rng = Random(102)
    a = [[rng.randint(-128, 127) for _ in range(k)] for _ in range(m)]
    b = [[rng.randint(-128, 127) for _ in range(n)] for _ in range(k)]
    a[0][:2] = [-128, 127]
    b[0][:2] = [-128, 127]
    columns = list(zip(*b))
    expected = [[sum(x * y for x, y in zip(row, col)) for col in columns] for row in a]
    return a, b, expected


def check_image(matrix):
    """Quantize actual signed RAM readback, then check every byte including gaps."""
    if len(matrix) != 84 or any(len(row) != 25 for row in matrix):
        raise ValueError("expected an 84x25 accumulator image")
    image = bytearray(24576)
    for group in range(4):
        for index, row in enumerate(matrix):
            y, x = divmod(index, 7)
            start = (group * 12 + y) * 512 + x * 8
            for lane, value in enumerate(row[group * 8:group * 8 + 8]):
                # Arithmetic shift floors; subtract one for ties below zero.
                rounded = (value + 8 - (value < 0)) >> 4
                image[start + lane] = min(127, max(-128, rounded)) & 255

    expected = reference.conv(*inputs(N5))
    if image != expected:
        offset = next(i for i, byte in enumerate(image) if byte != expected[i])
        raise ValueError(f"N5 image at {offset:#x}: got {image[offset]}, expected {expected[offset]}")
    return {"bytes": len(image), "crc32": f"{crc32(image):08x}"}
