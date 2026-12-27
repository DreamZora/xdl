"""Change only runtime payloads. Keep configuration and the original CRC check."""
from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest
import json
from zlib import crc32

from .audit import require
from .build import BASE, BLOB, OUT, digest, environment, invoke, verify
from .reference import feature_offset, FEATURE_SIZE, conv
from .reference.__main__ import inputs, bus


def mutate(original, case):
    data = bytearray(original)
    for y in range(33):
        for x in range(24):
            if case == "layout":
                a, b = (feature_offset(y, x, c) for c in (0, 8))
                data[a:a+8], data[b:b+8] = original[b:b+8], original[a:a+8]
            elif case == "tail":
                data[feature_offset(y, x, 54)] = 0
            elif case == "padding":
                data[feature_offset(y, x, 55)] ^= 255
            else:
                raise ValueError(case)
    if data == original:
        raise ValueError("mutation had no effect")
    return bytes(data)


def run(case):
    original, weights = inputs(BASE)
    data = mutate(original, case)
    image = bytearray(BLOB.read_bytes())
    pos = 2*9+FEATURE_SIZE
    image[pos:pos+0xeb40] = data[:0xeb40]
    work = BASE/("change-"+case)
    work.mkdir(exist_ok=True)
    blob = work/"trace.bin"
    blob.write_bytes(image)
    test = work/"test.log"
    # Some upstream revisions report the failed CRC only in the log.
    invoke([OUT/"fetched/VNV_nvdla", "trace.bin"], test, work, timeout=300, codes=(0, 1))
    expected = conv(data, weights)
    actual = bus(test, data, weights, expected)
    require(not actual["mismatches"], 0, f"{case}: changed-input oracle")
    passed = case == "padding"
    require((crc32(expected) == 0x3d870ff3) == passed, 0, f"{case}: CRC sensitivity")
    with test.open("rb") as f:
        f.seek(-256, 2)
        tail = f.read()
    require(b"done at 175172 ticks" in tail and
            (b"*** PASS" if passed else b"*** FAIL: test failed due to output mismatch") in tail,
            0, f"{case}: expected completion")
    first = {}
    with test.open("rb") as stream, (BASE/"fetched.log").open("rb") as baseline:
        for a, b in zip_longest(stream, baseline):
            require(a and b, 0, f"{case}: changed event count")
            if a == b or not a.startswith(b"N5 "):
                continue
            x, y = a.split(), b.split()
            require(x[:3] == y[:3], 0, f"{case}: changed event order")
            kind = x[1].decode()
            t = int(x[2])
            if kind == "dot":
                if x[10] == y[10]:
                    continue
            elif kind == "sum":
                if x[8] == y[8]:
                    continue
            elif kind == "Q":
                require(x[3:12] == y[3:12] and x[13:] == y[13:], t, "changed address or control")
                if x[3:5] != [b"1", b"1"]:
                    continue
            first.setdefault(kind, t)
    required = {"R", "bank"} | (set() if passed else {"dot", "sum", "Q"})
    require(set(first) == required, 0, f"{case}: unexpected differences {first}")
    return dict(original_crc_accepted=passed, first_changed_tick=first, crc=actual["crc"],
                input=digest(blob), output=actual["sha256"], log=digest(test))


if __name__ == "__main__":
    environment()
    verify()
    cases = ("layout", "tail", "padding")
    with ThreadPoolExecutor(max_workers=3) as pool:
        print(json.dumps(dict(zip(cases, pool.map(run, cases), strict=True)), sort_keys=True, indent=2))
