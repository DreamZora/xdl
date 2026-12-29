"""Deterministic independent pin expectations. No implementation imports."""
from itertools import product
from random import Random


def words(numbers, width):
    return sum((number % (1 << width)) << (i * width) for i, number in enumerate(numbers))


def inventory():
    coordinates = list(product(range(3), range(2), range(3)))
    tables = [list(range(-9, 9)), [0]*18, [-16]*18, [15]*18]
    for pos in range(18):
        for bit in range(5):
            values = [0]*18
            values[pos] = -16 if bit == 4 else 1 << bit
            tables.append(values)
    for values in tables:
        grid = dict(zip(coordinates, values, strict=True))
        for point in product(range(4), range(2), range(4)):
            level, aisle, cell = point
            number = grid.get(point, 0)
            yield (dict(stock=words(values, 5), floor=level, aisle=aisle, bin=cell),
                   dict(hit=int(point in grid), deficit=int(number < 0), amount=number % 32,
                        corner=grid[2, 1, 2] % 32))


def thermometry():
    rng = Random(114)
    for first, second in product(range(-8, 8), repeat=2):
        # Ensure each target lane can see all 256 ordered signed comparisons.
        for lane in range(4):
            batches = [[rng.randrange(-8, 8) for _ in range(4)] for _ in range(3)]
            batches[0][lane] = first
            batches[1][lane] = second
            batches[2][lane] = -1 - second
            data = words([v for batch in batches for v in batch], 4)
            for sample, active in product(range(4), range(2)):
                ok = active and sample < len(batches)
                value = batches[sample][lane] if ok else 0
                yield (dict(values=data, sample=sample, lane=lane, active=active),
                       dict(ok=int(ok), reading=value % 16, colder=int(ok and value < first)))


# Apply shape to the parent only; other faults to the leaf.
# Each mutation must either produce the specified rejection or violate the pin oracle.
FAULTS = {
    "axes": ("items[floor][aisle][bin]", "items[bin][aisle][floor]", "E_MISMATCH"),
    "corner": ("items[2][1][2]", "items[2][1][3]", "E_RANGE"),
    "shape": ("array Rack[3, 2, 3]", "array Rack[2, 3, 3]", "E_TYPE"),
    "missing_bounds": ("in_bounds(items, floor, aisle, bin)", "1", "E_MISMATCH"),
    "encoding": ("selected < 0", "as_uint(selected) < 0", "E_MISMATCH"),
}
