"""Generate independent expectations for the two external IP examples."""
import argparse
from itertools import product
import json


def impulse_filter(width):
    limit = 1 << (width - 1)
    values = range(-limit, limit) if width <= 3 else (-limit, -1, 0, 1, limit - 1)
    for window in product(values, repeat=3):
        median = sorted(window)[1]
        pins = dict(zip(("left", "center", "right"), (x % (2 * limit) for x in window)))
        yield dict(inputs=pins, expect=dict(filtered=median % (2 * limit),
                                           replaced=int(median != window[1])))


def packet_meter(width):
    full = (1 << width) - 1
    # Reset beats a transfer. Then force hold, wrap, and reset during a pause.
    prefix = [
        (1, 1, 0, 1, full, full),
        (0, 1, 0, 0, 1, full),
        (0, 1, 1, 1, full, full),
        (0, 0, 0, 0, full, 0),
        (0, 1, 0, 1, full, full),
        (0, 1, 0, 0, 1, 0),
        (0, 1, 0, 1, 1, 1),
        (1, 1, 1, 0, 1, full),
    ]
    sizes = sorted({0, 1, full // 2, full})
    sweep = product((0,), (0, 1), (0, 1), (0, 1), sizes, sizes)
    accepted = 0
    modulus = 1 << (width + 1)
    for i, (rst, valid, pause, framed, payload, header) in enumerate([*prefix, *sweep]):
        pins = dict(rst=rst, valid=valid, pause=pause, framed=framed,
                    payload=payload, header=header)
        row = dict(inputs=pins)
        if i:
            row["before"] = dict(ready=1 - pause, bytes_seen=accepted % modulus)
        if rst:
            accepted = 0
        elif valid and not pause:
            accepted += payload + framed * header
        row["expect"] = dict(ready=1 - pause, bytes_seen=accepted % modulus)
        yield row


def jsonl(rows):
    return "".join(json.dumps(row) + "\n" for row in rows)


if __name__ == "__main__":
    examples = {"impulse_filter": impulse_filter, "packet_meter": packet_meter}
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("top", choices=examples)
    parser.add_argument("width", type=int)
    args = parser.parse_args()
    if args.width < 1:
        parser.error("width must be positive")
    print(jsonl(examples[args.top](args.width)), end="")
