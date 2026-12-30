"""Expected traces from a time-indexed stream of coefficient products."""
import json
from random import Random

CASES = {"default": (2, 16, 1), "irregular": (5, 7, 3), "stress": (53, 5, 7)}


def stream(n, d, span):
    """One load per accepted edge. Prime every word before using the array."""
    yield dict(rst=1, take=0, load=1, lane=0, addr=0, weight=255, sample=0)
    for addr in range(d):
        for lane in range(n):
            weight = (41 * lane + 17 * addr + 199) % 256
            yield dict(rst=0, take=0, load=1, lane=lane, addr=addr, weight=weight, sample=0)
    # A load concurrent with a sample uses the OLD coefficient even at bank 0.
    yield dict(rst=0, take=1, load=1, lane=0, addr=0, weight=0, sample=15)
    yield dict(rst=0, take=1, load=0, lane=0, addr=0, weight=0, sample=15)
    rng = Random(153)
    for i in range(96):
        yield dict(rst=int(i == 45), take=int(i % 5 != 3), load=int(i % 3 == 0),
                   lane=rng.getrandbits((n-1).bit_length()),
                   addr=rng.getrandbits((d-1).bit_length()),
                   weight=rng.randrange(256), sample=rng.randrange(16))
    # Drain all groups, then observe every sum, including an incomplete group.
    for i in range(span + n):
        yield dict(rst=0, take=0, load=0, lane=i % n, addr=0, weight=0, sample=0)


def output(k, name):
    return f"correlator.tap$gen${k}.compute.{name}"


def rows(n, d, span, *, instrumented=False):
    coeff = [[None] * d for _ in range(n)]
    history = []
    sums = [0] * n
    due = {}
    valid = set()

    def visible(lane):
        outputs = dict(total=sums[lane] if lane < n else 0, valid=int(lane in valid))
        if instrumented:
            for k in range(n):
                outputs[output(k, "total")] = sums[k]
                outputs[output(k, "valid")] = int(k in valid)
        return outputs

    for i, pins in enumerate(stream(n, d, span)):
        lane = pins["lane"]
        out = dict(inputs=pins)
        if i:
            out["before"] = visible(lane)
        if pins["rst"]:
            sums = [0] * n
            valid = set()
            history.clear()
            due.clear()
        else:
            history.append(pins)
            valid = set(due)
            for k, product in due.items():
                sums[k] = (sums[k] + product) % 4096
            due.clear()
            # A tap at distance r sees the event r cycles ago. Coefficients
            # are read locally at that arrival, not when the stream entered.
            for k in range(n):
                delay = k % span
                if delay >= len(history):
                    continue
                event = history[-delay-1]
                if event["take"]:
                    index = event["addr"]
                    due[k] = event["sample"] * (coeff[k][index] if index < d else 0)
            if pins["load"] and lane < n and pins["addr"] < d:
                coeff[lane][pins["addr"]] = pins["weight"]
        yield out | {"expect": visible(lane)}


def trace(n, d, span):
    return "".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows(n, d, span))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shape", type=int, nargs=3, metavar=("N", "D", "S"))
    args = parser.parse_args()
    print(trace(*args.shape), end="")
