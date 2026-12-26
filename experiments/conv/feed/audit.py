"""Check an ordered transfer log, then multiply the words as 126 padded tiles."""
from hashlib import sha256
import json


# Build an independent NHWC index tensor, then enumerate each 3 x 3 window.
_IMAGE = [[[3 * (y * 9 + x) + c for c in range(3)] for x in range(9)] for y in range(7)]
_WINDOWS = [[a for row in _IMAGE[y:y + 3] for pixel in row[x:x + 3] for a in pixel]
            for y in range(5) for x in range(7)]


def _lanes(where, base, word, addresses, expected, data, poison):
    if addresses != expected:
        raise ValueError(f"{where} {base} addresses: {addresses} != {expected}")
    if not 0 <= word <= 0xffffffff:
        raise ValueError(f"{where} {base}: expected a 32-bit word")
    lanes = word.to_bytes(4, "little")
    values = []
    for i, (byte, addr) in enumerate(zip(lanes, expected)):
        want = poison if addr is None else data[addr] % 256
        if byte != want:
            raise ValueError(f"{where} {base}[{i}] at {addr}: {byte} != {want}")
        signed = byte - 256 if byte >= 128 else byte
        values.append(0 if addr is None else signed)
    return values


def _quantize(value, n):
    numerator = 3 * (value + (128, -128, 127, -127, 0)[n])
    floor, r = divmod(numerator, 256)
    rounded = floor + int(r > 128 or (r == 128 and floor % 2))
    return max(-128, min(rounded, 127))


def audit(case, stream):
    """Return the complete address, operand, partial sum and writeback trace."""
    if len(stream) != 486:
        raise ValueError(f"{case.name}: expected 486 accepted transfers, got {len(stream)}")
    loads, starts, writes = [], [], []
    # Two slots in each of four k banks, each entry holding one A and one B word.
    slots = [[None] * 4 for _ in range(2)]
    sums = [None] * 175
    for i, beat in enumerate(stream):
        pair, k = divmod(i, 27)
        mb, nb = divmod(pair, 2)
        where = f"{case.name} transfer {i} ({mb},{nb},{k})"
        if (beat.mb, beat.nb, beat.k) != (mb, nb, k):
            raise ValueError(f"{where}: out of order")
        rows = range(mb * 4, mb * 4 + 4)
        cols = range(nb * 4, nb * 4 + 4)
        a_addr = tuple(_WINDOWS[m][k] if m < 35 else None for m in rows)
        b_addr = tuple(k + 27 * n if n < 5 else None for n in cols)
        a = _lanes(where, "A", beat.a, beat.a_addr, a_addr, case.pixels, 0xa5)
        b = _lanes(where, "B", beat.b, beat.b_addr, b_addr, case.weights, 0x5a)
        kb, bank = divmod(k, 4)
        slot = len(starts) % 2
        slots[slot][bank] = a, b
        loads.append(dict(mb=mb, nb=nb, k=k, slot=slot, bank=bank, a_addr=a_addr,
                          b_addr=b_addr, a=beat.a, b=beat.b))
        if bank != 3 and k != 26:
            continue

        # Tail slot 3 can still contain words left by the previous user.
        # Mask it in the consumer without issuing a dummy external transfer.
        width = bank + 1
        a_tile = [[slots[slot][t][0][r] if t < width else 0 for t in range(4)] for r in range(4)]
        b_tile = [slots[slot][t][1] if t < width else [0] * 4 for t in range(4)]
        partial = []
        if kb == 0:
            acc = [0] * 16
        for r, m in enumerate(rows):
            for c, n in enumerate(cols):
                index = 4 * r + c
                product = sum(a_tile[r][t] * b_tile[t][c] for t in range(4))
                acc[index] += product
                partial.append(product)
                if m >= 35 or n >= 5:
                    if acc[index]:
                        raise ValueError(f"{where} PE[{r},{c}]: nonzero masked result")
                    continue
                if k != 26:
                    continue
                dest = 5 * m + n
                value = acc[index]
                quantized = _quantize(value, n)
                if sums[dest] is not None or (value, quantized) != (case.sums[dest], case.quantized[dest]):
                    raise ValueError(f"{where} PE[{r},{c}]: bad output at {dest} ({value}, {quantized})")
                sums[dest] = value
                writes.append(dict(dest=dest, mb=mb, nb=nb, row=r, col=c, value=value, q=quantized))
        starts.append(dict(mb=mb, nb=nb, kb=kb, slot=slot, banks=width,
                           a=a_tile, b=b_tile, partial=partial, cumulative=acc.copy()))
    if len(starts) != 126 or None in sums:
        raise ValueError(f"{case.name}: incomplete schedule")
    return dict(loads=loads, starts=starts, writes=writes)


def summary(trace):
    def record(rows):
        raw = json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()
        return dict(count=len(rows), sha256=sha256(raw).hexdigest())

    return {key: record(rows) for key, rows in trace.items()}
