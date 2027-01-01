"""Pin-time expectations and a byte-only reader. No production output except image.bit."""
from argparse import ArgumentParser
from itertools import product
import json
from pathlib import Path

from .delta.oracle import audit as delta_image
from .relay.oracle import audit as relay_image


def delta_vectors(early):
    # A full rising-edge trial includes a deliberate excursion while the clock is low.
    active = {(1, 1, 0, 1), (0, 0, 1, 0)}
    if early:
        active.add((1, 1, 0, 0))
    prior = None
    # Put the two sharp regressions first; then enumerate all 32 transitions.
    trials = [(0, 0, 1, 1, 0), (0, 1, 1, 1, 0), *product(range(2), repeat=5)]
    for x, y, a, b, clear in trials:
        for clk, rst, u, v in ((0, 1, 0, 0), (1, 1, 0, 0), (0, 0, x, y), (1, 0, x, y),
                               (0, clear, a, b), (0, clear, 1-a, 1-b), (0, clear, a, b),
                               (1, clear, a, b)):
            if clk:
                prior = (0, 0) if rst else (u, v)
            want = None
            if prior is not None:
                sample = (u, v, *prior)
                want = dict(pulse=int(sample in active),
                            warning=int(sample[:3] in {(1, 0, 0), (0, 1, 1)}))
            yield dict(clk=clk, rst=rst, a=u, b=v), want


def relay_vectors():
    pins = ("near", "far", "blind", "trim", "permit")
    stream = [(1, 0), *((0, n) for n in range(32)), (0, 0),
              (0, 17), (0, 10), (1, 31), (0, 17), (0, 0)]
    prior, want = 0, None
    for clear, sample in stream:
        inputs = dict(zip(pins, map(int, f"{sample:05b}")))
        yield dict(clk=0, rst=clear, **inputs), want
        passage = prior >> 2 in (2, 4)
        want = dict(shutter=int(not clear and passage and prior & 1),
                    chirp=int(not clear and (passage != bool(prior & 2))))
        prior = 0 if clear else sample
        yield dict(clk=1, rst=clear, **inputs), want


def relay_steps(data):
    config = int.from_bytes(data[1:], "little")
    def bit(i):
        return (config >> i) & 1
    west, east = bit(37), bit(38)
    state = None
    for row, (inputs, want) in enumerate(relay_vectors(), 1):
        if inputs["clk"]:
            if inputs["rst"]:
                state = (0,) * 7
            else:
                n, f, z, t, p = state[:5]
                u = bit(8 + f + 2*z + 4*n) if west else bit(z + 2*n + 4*f)
                v = bit(16 + n + 2*f + 4*z) if east else bit(z + 2*n + 4*f)
                state = (inputs["near"], inputs["far"], inputs["blind"], inputs["trim"],
                         inputs["permit"], bit(24 + u + 2*p), bit(28 + t + 2*v))
        if want is not None and state[5:] != (want["shutter"], want["chirp"]):
            raise ValueError((row, state, want))
    return row


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("model", choices=("iris", "rye", "bramble"))
    parser.add_argument("--early", action="store_true")
    parser.add_argument("--swap", action="store_true")
    parser.add_argument("--repin", action="store_true")
    parser.add_argument("--grade")
    parser.add_argument("--profile")
    parser.add_argument("--period", type=int, default=1000)
    parser.add_argument("--gap", action="store_true")
    args = parser.parse_args()
    image = args.image.read_bytes()
    if args.model != "bramble":
        result = dict(replay=delta_image(image, args.model, args.early, args.swap, args.repin))
    else:
        if args.profile:
            result = relay_image(image, args.profile, args.grade, args.period, args.gap)
        else:
            # Legacy flow has no profile. Check the physical encoding and
            # function of either permissible cover, not a default preference.
            if len(image) != 6 or image[0] != 113 or image[5] & 128:
                raise ValueError("invalid legacy frame")
            w, e = (image[5] >> 5) & 1, (image[5] >> 6) & 1
            active = int(not (w and e)) + 2*w + 4*e + 24
            if image[5] & 31 != active:
                raise ValueError("legacy selection did not activate required positions")
            result = dict(select=[w, e])
        result["events"] = relay_steps(image)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
