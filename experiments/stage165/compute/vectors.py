"""Generate a coefficient history and score a frame from independent integer products."""
from collections import Counter
from random import Random

SHAPES = ((5, 4), (3, 5), (33, 3))


def pack(samples):
    return sum((value & 31) << (5 * k) for k, value in enumerate(samples))


def signed(word):
    return (word & 15) - (word & 16)


def stimulus(n, d, public):
    def pins(**kwargs):
        return dict(rst=0, issue=0, row=0, adc=0, rotate=0, load=0,
                    antenna=0, slot=0, pair=0, mask=0) | kwargs

    yield pins(rst=1)
    # Materialize only rows that will be read. No implicit power-on values.
    for row in range(1 if public else d):
        for j in range(n):
            weights = pack((-16, 15)) if row == j == 0 else pack((j - 3*row, 8 - 7*j + row))
            yield pins(load=1, antenna=j, slot=row, pair=weights, mask=1023)
    frame = pack(-16 if j == 0 else 9 - 5*j for j in range(n))
    yield pins(issue=1, adc=frame, rotate=1)
    # The pair changes on the same edge as this request. It affects only
    # subsequent requests, never the frame already in flight.
    yield pins(issue=1, adc=frame, load=1, antenna=0, pair=pack((3, -1)), mask=31)
    yield pins(issue=1, adc=frame, rotate=1 << (n-1))
    yield pins(rotate=1)
    yield pins()
    if public:
        return

    # A simultaneous reset must cancel a pending result and suppress a store.
    yield pins(issue=1, adc=frame)
    yield pins(rst=1, issue=1, load=1, mask=1023, pair=0)
    yield pins(issue=1, adc=frame, rotate=(1 << n) - 1)
    # Negating a five-bit -16 before multiplication loses a sign bit.
    for lane in range(n):
        yield pins(load=1, antenna=lane, pair=pack((-16, -16)), mask=1023)
    yield pins(issue=1, adc=pack([-16] * n), rotate=(1 << n) - 1)
    yield pins(issue=1, adc=pack([-16] * n))
    rng = Random(165000 + n)
    for i in range(140):
        row = rng.getrandbits((d-1).bit_length())
        yield pins(rst=int(i == 79), issue=int(i % 5 != 1), row=row, adc=rng.getrandbits(5*n),
                   rotate=rng.getrandbits(n), load=int(i % 3 != 2),
                   antenna=rng.getrandbits((n-1).bit_length()),
                   slot=row if i % 2 else rng.getrandbits((d-1).bit_length()),
                   pair=rng.getrandbits(10), mask=[0, 992, 31, 1023, rng.getrandbits(10)][i % 5])
    # Isolate each lane's two signed coefficients at every valid address.
    for row in range(d):
        for j in range(n):
            yield pins(issue=1, row=row, adc=1 << (5*j))
    yield pins()
    yield pins()


def frames(n, d, rotate, *, public=False, faulty_forward=False):
    coeff = {}
    writes = [[] for _ in range(n)]
    outputs = dict(valid=0, i_sum=0, q_sum=0)
    stats = Counter()
    due = None
    rows = []
    modulus = 1 << (10 + (n-1).bit_length())
    for i, pins in enumerate(stimulus(n, d, public), 1):
        step = dict(inputs=pins)
        if i > 1:
            step["before"] = outputs.copy()
        if pins["rst"]:
            stats["canceled"] += int(due is not None)
            outputs = dict(valid=0, i_sum=0, q_sum=0)
            due = None
        else:
            if due is None:
                outputs["valid"] = 0
            else:
                stats["delivered"] += 1
                outputs = dict(valid=1, i_sum=due[0] % modulus, q_sum=due[1] % modulus)
                due = None
            if pins["issue"]:
                stats["issued"] += 1
                real = imag = 0
                for j in range(n):
                    weight = coeff[j, pins["row"]] if pins["row"] < d else 0
                    # Used only to check hardware generated from the known bad starting point.
                    if (faulty_forward and pins["load"] and pins["antenna"] == j
                            and pins["slot"] == pins["row"] < d):
                        weight = (weight & ~pins["mask"]) | (pins["pair"] & pins["mask"])
                    x = signed(pins["adc"] >> (5*j))
                    a, b = signed(weight), signed(weight >> 5)
                    if rotate and pins["rotate"] & (1 << j):
                        a, b = -b, a
                    real += x * a
                    imag += x * b
                due = real, imag
            lane, addr = pins["antenna"], pins["slot"]
            if pins["load"] and lane < n and addr < d:
                data, mask = pins["pair"], pins["mask"]
                writes[lane].append([i, addr, data, mask])
                stats["partial"] += int(0 < mask < 1023)
                stats["zero_mask"] += int(mask == 0)
                stats["collisions"] += int(mask and pins["issue"] and addr == pins["row"])
                # Unwritten bits have no value until explicitly initialized.
                old = coeff[lane, addr] if mask != 1023 else 0
                coeff[lane, addr] = old ^ ((old ^ data) & mask)
        step["expect"] = outputs.copy()
        rows.append(step)
    assert due is None and stats["issued"] == stats["delivered"] + stats["canceled"]
    return rows, writes, dict(stats)
