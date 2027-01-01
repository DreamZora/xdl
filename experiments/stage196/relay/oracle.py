"""Check the physical graph, function, timing, occupation and profile winner."""
from argparse import ArgumentParser
from fractions import Fraction
from itertools import product
from pathlib import Path

# Independent total path lengths in ps (including 80 ps in fixed arcs).
DELAY = {"lark": (980, 120), "moth": (910, 430), "swift": (970, 790),
         "finch": (860, 790), "tern": (680, 650)}
PROFILES = ("area-3", "area-2", "area-1", "balanced-1", "balanced-2",
            "balanced-3", "timing-1", "timing-2", "timing-3")
WINNERS = dict(lark="CDDDDDDDD", moth="CCDDDDDDD", swift="CCCCDDDDD",
               finch="CCCCCDCDD", tern="CCCCCCCCD")


def rank(profile, area, timing):
    a, t = area, timing
    return {"area-3": (a, t), "area-2": 4*a + t, "area-1": 2*a + t,
            "balanced-1": a + t, "balanced-2": a*a + t*t,
            "balanced-3": (max(a, t), a + t), "timing-1": a + 2*t,
            "timing-2": a + 4*t, "timing-3": (t, a)}[profile]


def options(grade, period, arc_missing):
    # west and east: 0 takes common, 1 takes the corresponding local source.
    for w, e in product(range(2), repeat=2):
        if arc_missing and e:
            continue
        ps = tuple(DELAY[grade][sel] for sel in (w, e))
        if max(ps) > period:
            continue
        used = (not (w and e), w, e, 1, 1)
        yield (w, e), used, Fraction(sum(used), 5), Fraction(max(ps), period), ps


def audit(image, profile, grade, period=1000, arc_missing=False):
    if len(image) != 6 or image[0] != 113 or image[5] & 128:
        raise ValueError("invalid image framing")
    packed = int.from_bytes(image[1:], "little")
    choices = sorted(options(grade, period, arc_missing),
                     key=lambda c: rank(profile, c[2], c[3]))
    if not choices:
        raise ValueError("no compliant image can exist")
    sel, used, area, timing, paths = choices[0]
    if period == 1000 and not arc_missing:
        manual = WINNERS[grade][PROFILES.index(profile)]
        if sel != {"C": (0, 0), "D": (1, 1)}[manual]:
            raise ValueError("frozen ranking disagreement")
    active = tuple(packed >> i & 1 for i in range(32, 37))
    west, east = packed >> 37 & 1, packed >> 38 & 1
    if active != used or (west, east) != sel:
        raise ValueError(((active, west, east), "expected", used, sel))
    for offset, on in zip((0, 8, 16), active):
        if not on and (packed >> offset & 255):
            raise ValueError(f"inactive LUT at {offset} must have default contents")
    # Exhaust every parallel sample at the launch bank. Complementary internal
    # encodings are allowed; it is the edge result at the pads that matters.
    for n, f, z, t, p in product(range(2), repeat=5):
        via = (packed >> (z + 2*n + 4*f) & 1,
               packed >> (8 + f + 2*z + 4*n) & 1,
               packed >> (16 + n + 2*f + 4*z) & 1)
        gate = packed >> (24 + via[west] + 2*p) & 1
        tone = packed >> (28 + t + 2*via[2*east]) & 1
        admitted = (n, f, z) in {(1, 0, 0), (0, 1, 0)}
        want = int(admitted and p), int(t != admitted)
        if (gate, tone) != want:
            raise ValueError(((n, f, z, t, p), (gate, tone), want))
    return dict(select=sel, A=str(area), T=str(timing), paths_ps=paths,
                slack_ps=[period - ps for ps in paths], samples=32)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("grade", choices=DELAY)
    parser.add_argument("--period", type=int, choices=[1000, 500, 400], default=1000)
    parser.add_argument("--arc-missing", action="store_true")
    args = parser.parse_args()
    print(audit(args.path.read_bytes(), args.profile, args.grade, args.period, args.arc_missing))
