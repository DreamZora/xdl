"""Independent INT8 reference for the fixed nv_small 24x33x55 workload.

No Verilator output, CMAC timing, or expected CRC participates in convolution.
The return value is the full memory image, including gaps and unused channels.
"""
from operator import mul

FEATURE_SIZE = 0xec40
WEIGHT_SIZE = 0x8680
OUTPUT_SIZE = 0x6000
FEATURE_BASE = 0x90008800
WEIGHT_BASE = 0xa0000100
OUTPUT_BASE = 0x80000000
PAD = 0x7b  # Low signed byte of CSC D_ZERO_PADDING_VALUE = 0xa27b.


def feature_offset(y, x, c):
    return (c // 8)*0x21c0 + y*0x100 + x*8 + c % 8


def weight_offset(k, y, x, c):
    """Compact groups of up to eight kernels and eight input channels."""
    first_k, first_c = k//8*8, c//8*8
    nk = min(8, 25-first_k)
    nc = min(8, 55-first_c)
    group = (first_k*55 + first_c*nk)*25
    return group + ((5*y+x)*nk + k-first_k)*nc + c-first_c


def output_offset(y, x, k):
    return (k // 8)*0x1800 + y*0x200 + x*8 + k % 8


def round_sum(value):
    """CACC shift by four, nearest with exact halves away from zero."""
    magnitude = (abs(value)+8)//16
    return -magnitude if value < 0 else magnitude


def int8(value):
    return max(-128, min(127, round_sum(value)))


def accumulators(features: bytes, weights: bytes):
    if (len(features), len(weights)) != (FEATURE_SIZE, WEIGHT_SIZE):
        raise ValueError(f"expected padded feature/weight windows of {FEATURE_SIZE}/{WEIGHT_SIZE} bytes")
    data = memoryview(features).cast("b")
    w = memoryview(weights).cast("b")
    pixels = {(y, x): tuple(data[feature_offset(y, x, c)] for c in range(55))
              for y in range(33) for x in range(24)}
    padding = (PAD,)*55
    kernels = [tuple(w[weight_offset(k, y, x, c)] for y in range(5) for x in range(5)
                     for c in range(55)) for k in range(25)]
    for oy in range(12):
        for ox in range(7):
            patch = tuple(v for y in range(oy*3-2, oy*3+3) for x in range(ox*4-2, ox*4+3)
                          for v in pixels.get((y, x), padding))
            for k, kernel in enumerate(kernels):
                yield oy, ox, k, sum(map(mul, patch, kernel))


def conv(features: bytes, weights: bytes) -> bytes:
    result = bytearray(OUTPUT_SIZE)
    for y, x, k, value in accumulators(features, weights):
        result[output_offset(y, x, k)] = int8(value) & 255
    return bytes(result)


def stages(log, features: bytes, weights: bytes):
    """Check intermediate transactions emitted by the N5 observation overlay."""
    from .pipeline import stages as compare
    return compare(log, features, weights)
