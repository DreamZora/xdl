"""Inputs and expected pins frozen before opening any candidate implementation."""

from itertools import product


def grid(rows, cols):
    """Seats numbered from the least significant nibble, occupied or vacant (0)."""
    for hot in range(-1, rows * cols):
        positions = list(product(range(rows), range(cols)))
        shift = {coord: 0 for coord in positions}
        if hot == -1:
            for number, coord in enumerate(positions, start=1):
                shift[coord] = number & 15
        else:
            shift[positions[hot]] = 15
        board = sum(person << (4 * i) for i, person in enumerate(shift.values()))
        for row, col in product(range(1 << (rows - 1).bit_length()), range(1 << (cols - 1).bit_length())):
            spot = (row, col)
            yield dict(board=board, row=row, col=col), dict(person=shift.get(spot, 0), hit=int(spot in shift))


def handoff():
    for active, relief, reserve in product(range(16), range(16), range(2)):
        yield dict(active=active, relief=relief, reserve=reserve), dict(
            now=relief if reserve else active, later=active if reserve else relief)


def badges():
    # Both a four-bit record and an independent four-bit enum cover these codes.
    for first, second, take in product(range(16), range(16), range(2)):
        yield dict(first=first, second=second, take=take), dict(chosen=(first, second)[take])


def bins():
    # Different layout from the roster. All-zero entries do not cancel a hit.
    for spot in range(-1, 6):
        data = {(a, b): 0 for a, b in product(range(2), range(3))}
        for n, key in enumerate(data):
            data[key] = (n + 1 if spot == -1 else 7 if n == spot else 0)
        packed = sum(value << (3 * i) for i, value in enumerate(data.values()))
        for bank, bin_no in product(range(2), range(4)):
            index = (bank, bin_no)
            yield dict(items=packed, bank=bank, slot=bin_no), dict(
                item=data.get(index, 0), valid=int(index in data))


def scales():
    for load, tare, bypass in product(range(8), range(8), range(2)):
        yield dict(load=load, tare=tare, bypass=bypass), dict(net=load if bypass else (load - tare) % 8)


def filters():
    for left, right, right_ok, reject in product(range(8), range(8), range(2), range(2)):
        yield dict(left=left, right=right, right_ok=right_ok, reject=reject), dict(
            result=right if right_ok and not reject else left)
