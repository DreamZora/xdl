"""Pin oracle: one flat logical address space, no storage bank emulation."""
from collections import Counter
from dataclasses import dataclass
from random import Random


@dataclass(frozen=True)
class Case:
    policy: str
    depth: int
    write_width: int
    read_width: int
    mask_grain: int
    readers: int

    @property
    def writers(self):
        return 2 if self.policy == "banked" else 1

    @property
    def width(self):
        return max(self.read_width, self.write_width)

    @property
    def capacity(self):
        return self.depth * self.width

    @property
    def name(self):
        return f"{self.policy}_{self.depth}"

    def address_bits(self, width):
        return max(1, (self.capacity // width - 1).bit_length())

    def ports(self):
        return (dict(rst=1, re=self.readers, we=self.writers,
                     ra=self.readers * self.address_bits(self.read_width),
                     wa=self.writers * self.address_bits(self.write_width),
                     data=self.writers * self.write_width,
                     mask=self.writers * self.write_width // self.mask_grain),
                dict(grant=self.writers, collision=1, q=self.readers * self.read_width))


CASES = [
    Case("single", 3, 12, 4, 2, 1),
    Case("replicate", 5, 4, 12, 2, 3),
    Case("banked", 2, 8, 8, 4, 2),
    Case("banked", 3, 4, 12, 2, 2),
    Case("banked", 5, 12, 4, 2, 3),
]


def words(value, count, bits):
    return [(value >> (i * bits)) & ((1 << bits) - 1) for i in range(count)]


def vectors(c):
    inputs, outputs = c.ports()
    grain = c.mask_grain
    full = (1 << grain) - 1
    read, write = c.read_width // grain, c.write_width // grain
    storage = [None] * (c.capacity // grain)
    q = [0] * (read * c.readers)
    all_read = (1 << c.readers) - 1
    all_write = (1 << c.writers) - 1
    wa_bits = c.address_bits(c.write_width)
    ra_bits = c.address_bits(c.read_width)
    preferred = 0
    rows, counts = [], Counter()

    def edge(*, we, wa, mask, data, ra, re, rst):
        nonlocal preferred
        pins = dict(we=we, wa=wa, mask=mask, data=data, ra=ra, re=re, rst=rst)
        wa = words(wa, c.writers, wa_bits)
        ra = words(ra, c.readers, ra_bits)
        data = words(data, write * c.writers, grain)
        pending = {}
        for i, addr in enumerate(wa):
            if rst or not (we >> i & 1):
                continue
            off = write * addr
            if off >= len(storage):
                counts["invalid_write"] += 1
                continue
            selected = {off + j: data[i * write + j] for j in range(write)
                        if mask >> (i * write + j) & 1}
            if selected:
                pending[i] = selected
            else:
                counts["empty_mask"] += 1

        conflict = len(pending) == 2 and not pending[0].keys().isdisjoint(pending[1])
        counts["collision"] += conflict
        same_bank = False
        if len(pending) == 2:
            # Only the arbitration rule needs row parity, never the storage model.
            a, b = (addr * c.write_width // c.width for addr in wa)
            same_bank = a % 2 == b % 2
            counts["double"] += not same_bank
            counts["same_row_disjoint"] += a == b and not conflict
            counts["other_row_same_bank"] += a != b and same_bank

        def grants():
            return [preferred] if same_bank else list(pending)

        def capture():
            known = sum(full << (grain * i) for i, v in enumerate(q) if v is not None)
            value = sum(v << (grain * i) for i, v in enumerate(q) if v is not None)
            return dict(grant=dict(value=sum(1 << i for i in grants()), known=all_write),
                        collision=dict(value=int(conflict), known=1), q=dict(value=value, known=known))

        before = capture() if rows else None
        win = grants()
        if rst:
            q[:] = [0] * len(q)
            preferred = 0
            counts["reset"] += 1
        else:
            for i, addr in enumerate(ra):
                if not (re >> i & 1):
                    counts[f"hold_{i}"] += 1
                    continue
                off = read * addr
                counts["invalid_read"] += off >= len(storage)
                counts["read_old"] += any(off <= key < off + read for j in win for key in pending[j])
                q[read*i:read*(i+1)] = storage[off:off+read] if off < len(storage) else [0] * read
            for i in win:
                counts[f"granted_{i}"] += 1
                for key, value in pending[i].items():
                    storage[key] = value
            if len(win) == 1:
                preferred = 1 - win[0]
        after = capture()
        counts["partial"] += 0 < after["q"]["known"] < (1 << outputs["q"]) - 1
        rows.append(dict(inputs=pins, before=before, after=after))
        return pending.keys() - set(win)

    def request(**kwargs):
        pins = dict.fromkeys(inputs, 0) | kwargs
        for i in edge(**pins):
            counts["retry"] += 1
            if edge(**dict(pins, we=1 << i, re=0)):
                raise AssertionError("single retry not granted")

    request(rst=1, we=1, mask=1, data=3)
    # With two writers, both grants must leave the initial priority unchanged.
    dual = c.writers == 2
    request(we=all_write, mask=1 + (int(dual) << write),
            wa=(c.width // c.write_width << wa_bits) if dual else 0, data=1)
    request(re=all_read)
    if dual:
        request(we=3, mask=2 + (1 << write), re=3, data=3)
        request(we=3, mask=1 + (1 << write), data=1)
    rng = Random(149 + c.depth)
    for addr in range(c.capacity // c.write_width):
        request(we=1, wa=addr, mask=(1 << write) - 1, data=rng.getrandbits(c.write_width))
    for i in range(512):
        if not i % 97:
            request(rst=1, we=all_write, mask=1, re=all_read)
        request(**{k: rng.getrandbits(w) for k, w in inputs.items() if k != "rst"})
    request(rst=1)
    for addr in range(c.capacity // c.read_width):
        # Visit the complete table through every reader, including the odd tail.
        request(re=all_read, ra=sum(addr << (i * ra_bits) for i in range(c.readers)))
    return rows, counts
