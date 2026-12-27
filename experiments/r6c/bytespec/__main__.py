"""Reconstruct the offline byte and burst report using only Python."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from . import BASE, SIZE, copy, plan
from .cases import CHUNKS, COMMAND, DST, IMAGE, SRC, first_errors, prefix, words
from .effects import Stop, check, check_plan

ARCHIVE = Path(__file__).with_name("results.json")


def lengths():
    counts = Counter()
    digest = sha256()
    for length in range(1, 4097):
        chunks = plan(SRC, DST, length)
        check_plan(SRC, DST, length, chunks)
        sizes = bytes(n for _, _, n in chunks)
        digest.update(length.to_bytes(2, "little") + sizes + b"\0")
        counts.update(sizes)
    return dict(commands=4096, bursts_by_bytes={str(k): n for k, n in sorted(counts.items())},
                split_sha256=digest.hexdigest())


def commands():
    # Sweep both sides of two distinct boundaries in both address orders.
    for left in range(BASE+0xff0, BASE+0x100c, 4):
        for right in range(BASE+0x2ff0, BASE+0x300c, 4):
            for n in range(1, 34):
                yield left, right, n
                yield right, left, n
    for n in (1, 2, 3, 4, 4095, 4096):
        last = BASE+SIZE-((n+3)//4)*4
        yield BASE, last, n
        yield last, BASE, n
        yield (BASE, BASE+4, n) if n <= 4 else (SRC, DST, n)


def successful():
    shapes = Counter()
    digest = sha256()
    beats = 0
    for src, dst, length in commands():
        check_plan(src, dst, length, plan(src, dst, length))
        writes = words(src, dst, length)
        final = copy(IMAGE, src, dst, length)
        check(IMAGE, src, dst, length, writes, final)
        shapes[str(writes[-1][2])] += 1
        beats += len(writes)
        for value in (src, dst, length):
            digest.update(value.to_bytes(4, "little"))
        digest.update(final)
    return dict(commands=sum(shapes.values()), physical_writes=beats,
                final_masks=dict(shapes), images_sha256=digest.hexdigest())


def failures():
    outcomes = Counter()
    records = words(*COMMAND)
    for index, (_, base, count) in enumerate(CHUNKS):
        start = base-DST
        earlier = records[:start//4]
        beats = (count+3)//4
        check(IMAGE, *COMMAND, earlier, prefix(start), stop=Stop("read_error", index, beats))
        outcomes["read_error"] += 1
        for cause in ("write_error", "reset"):
            for accepted in (range(beats+1) if cause == "reset" else (beats,)):
                # Ground truth is a set of byte intervals, independent of
                # little-endian words and physical write strobes.
                for applied in range(1 << accepted):
                    final = bytearray(prefix(start))
                    writes = list(earlier)
                    for i in range(accepted):
                        if applied & (1 << i):
                            writes.append(records[start//4+i])
                            offset = start + 4*i
                            size = min(4, count - 4*i)
                            lo, hi = SRC-BASE+offset, DST-BASE+offset
                            final[hi:hi+size] = IMAGE[lo:lo+size]
                    check(IMAGE, *COMMAND, writes, bytes(final), stop=Stop(cause, index, accepted))
                    outcomes[cause] += 1
    return dict(outcomes)


def report():
    return dict(window=dict(base=BASE, size=SIZE, image_sha256=sha256(IMAGE).hexdigest()),
                all_lengths=lengths(), full_copies=successful(), interruptions=failures(),
                first_errors=first_errors())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--json", type=Path)
    cli.add_argument("--check", action="store_true", help="compare to the checked-in results")
    args = cli.parse_args()
    result = report()
    payload = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.check and payload != ARCHIVE.read_text():
        raise ValueError("byte or split results differ from the archived report")
    if args.json:
        args.json.parent.mkdir(exist_ok=True, parents=True)
        args.json.write_text(payload)
    print(f"{result['all_lengths']['commands']} lengths, {result['full_copies']['commands']} copies, "
          f"{sum(result['interruptions'].values())} interruptions, "
          f"{len(result['first_errors'])} injected faults PASS")


if __name__ == "__main__":
    main()
