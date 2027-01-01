"""Read back only the physical image. No placement, netlist or compiler output."""
from argparse import ArgumentParser
from itertools import product
from pathlib import Path


def audit(image, part, early=False, swap=False, repin=False):
    if part == "iris":
        head, order = 195, "little"
        big, small = range(16), range(16, 24)
    else:
        head, order = 173, "big"
        big = (3, 12, 4, 7, 14, 2, 9, 5, 15, 6, 0, 10, 13, 8, 1, 11)
        small = (20, 21, 5, 22, 19, 16, 18, 6)
    if len(image) != 5 or image[0] != head:
        raise ValueError("wrong frame")
    if repin and part != "iris":
        raise ValueError("address edit belongs to iris")
    bits = [byte >> (i if order == "little" else 7 - i) & 1
            for byte in image[1:] for i in range(8)]
    if bits[25:] != [1] * 7 or bits[24] != int(swap):
        raise ValueError(f"unpowered logic, broken branch or wrong outputs: {bits[24:]}")
    if part == "rye" and (bits[17] or bits[23]):
        raise ValueError("reserved cells changed")

    def observe(a, b, x, y):
        if part == "iris":
            u = (a, b, x, y) if repin else (x, b, a, y)
            v = (b, x, a)
        else:
            u, v = (y, a, b, x), (x, a, b)
        long_row = sum(k << i for i, k in enumerate(u))
        short_row = sum(k << i for i, k in enumerate(v))
        pads = (bits[big[long_row]], bits[small[short_row]])
        if bits[24]:
            pads = pads[::-1]
        return pads[::-1] if swap else pads

    # Each initial state is reached with reset, then one sample. Check the
    # following transition on both sides of the edge, including another reset.
    for x, y, a, b, reset in product(range(2), repeat=5):
        for phase, (prev_a, prev_b) in (
            ("before", (x, y)), ("after", (0, 0) if reset else (a, b))
        ):
            event = (a, b, prev_a, prev_b)
            markers = {(1, 1, 0, 1), (0, 0, 1, 0)}
            if early:
                markers.add((1, 1, 0, 0))
            warnings = {(1, 0, 0), (0, 1, 1)}
            want = int(event in markers), int(event[:3] in warnings)
            got = observe(*event)
            if got != want:
                raise ValueError((phase, event, reset, got, want))
    return "32 transitions, 64 observations"


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("part", choices=["iris", "rye"])
    parser.add_argument("--early", action="store_true")
    parser.add_argument("--swap", action="store_true")
    parser.add_argument("--repin", action="store_true")
    args = parser.parse_args()
    print(audit(args.path.read_bytes(), args.part, args.early, args.swap, args.repin))
