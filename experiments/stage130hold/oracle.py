"""An ordered list of physical taps and a dictionary of pad coordinates."""
from itertools import product
from random import Random


def calibration():
    # Six five-bit calibration words, not a RAM. Exercise unknown selectors by
    # intersecting complete worlds, never comparing an x as a wildcard.
    points = list(product(range(3), range(2)))
    scans = list(product(range(2), range(3)))
    controls = list(map("".join, product("01x", repeat=5)))
    for baseline, replacement in [(0, 31), ((1 << 30)-1, 0), (0x18c5af21, 10),
                                  (0x39e7173a, 22), (0x2108421, 1)]:
        cells = {xy: (baseline >> (5 * k)) & 31 for k, xy in enumerate(points)}
        for control in controls:
            variants = []
            for bits in product(*("01" if b == "x" else b for b in control)):
                bank, tap, blank = int("".join(bits[:2]), 2), int("".join(bits[2:4]), 2), bits[4]
                changed = cells.copy()
                if (bank, tap) in changed:
                    changed[bank, tap] = replacement
                if blank == "1":
                    changed[1, 1] = 0
                variants.append(dict(
                    prior=f"{baseline:030b}",
                    patched="".join(f"{changed[xy]:05b}" for xy in reversed(points)),
                    scan="".join(f"{changed[b,t]:05b}" for t, b in reversed(scans)),
                    window="".join(f"{changed[b,1]:05b}" for b in (2, 1)),
                    trim=f"{changed[1,1] & 15:04b}", alarm=str(changed[1,1] >> 4)))
            common = {}
            for pin in variants[0]:
                columns = zip(*(v[pin] for v in variants), strict=True)
                common[pin] = "".join(col[0] if len(set(col)) == 1 else "x" for col in columns)
            yield (dict(zip("abcdef", [f"{cells[p]:05b}" for p in points], strict=True),
                        value=f"{replacement:05b}", bank=control[:2], tap=control[2:4],
                        blank=control[-1]), common)


def console():
    rng = Random(301764)
    for gain, monitor in product(range(16), repeat=2):
        pads = {(s, t): rng.randrange(16) for s, t in product(range(2), range(3))}
        pads[1, 2] = monitor
        for side, track, armed in product(range(4), range(4), range(2)):
            mix = pads.copy()
            if armed and (side, track) in mix:
                mix[side, track] = gain
            yield (dict(zip("abcdef", (f"{g:04b}" for g in pads.values()), strict=True),
                        side=f"{side:02b}", track=f"{track:02b}", armed=str(armed), gain=f"{gain:04b}"),
                   dict(levels="".join(f"{n:04b}" for n in reversed(mix.values())),
                        monitor="".join(f"{mix[s,t]:04b}" for t in (2, 1) for s in (1, 0))))


# Same-width edits that compile must fail on the first differing output.
FAULTS = {
    "origin": ("array_slice(Window, final_map, 1, 1)", "array_slice(Window, final_map, 0, 1)", "pins"),
    "axes": ("grid, bank, tap, value", "grid, tap, bank, value", "pins"),
    "priority": ("blank ? cleared : written", "blank ? grid : written", "pins"),
    "lane": ("a, b, c, d, e, f", "a, b, d, c, e, f", "pins"),
    "oor": ("array_set(written, 1, 1,", "array_set(written, 1, 2,", "reject"),
    "repeat": ("array_permute(Scan, final_map, 1, 0)", "array_permute(Scan, final_map, 1, 1)", "reject"),
    "shape": ("array Scan[2, 3]", "array Scan[3, 2]", "reject"),
    "element": ("array Window[2, 1]: Cell", "array Window[2, 1]: uint[5]", "reject"),
}
