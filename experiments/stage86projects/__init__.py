"""One live multipackage task. The sealed task has a separate author and entry."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORKSPACE = HERE / "workspace"
LEAF = "measure/lib/signal/Threshold.xdl"
IMAGE = "measure/limits.hex"


def stimulus():
    # rst, valid, profile, sample, ready. A blocked sender holds the offer.
    yield from (
        (1, 0, 0, 0, 0),
        (0, 1, 1, 32, 0),    # boundary changes with strict comparison or new image
        (0, 1, 2, 1, 0),     # filtered sample passes a blocked event
        (0, 1, 0, 88, 1),
        (0, 1, 2, 206, 0),
        (0, 1, 2, 206, 0),
        (0, 1, 2, 206, 1),   # retire and replace
        (1, 1, 3, 255, 1),   # cancel a pending event, ignore incoming
        (0, 0, 0, 80, 0),
    )
    for value in range(256):
        for profile in range(4):
            yield 0, 1, profile, value, 1
    yield 0, 0, 0, 0, 1


def oracle(*, strict=False, image=False, invert=False):
    """One-entry transaction queue. Sample both phases using this edge's pins."""
    bounds = (0, 33 if image else 32, 127, 255)
    pending = []
    position = 0
    for i, (rst, valid, profile, value, ready) in enumerate(stimulus()):
        hit = value > bounds[profile] if strict else value >= bounds[profile]

        def outputs():
            return dict(ready_in=int(not pending or ready or not hit),
                        valid_out=int(bool(pending)), record_out=pending[0] if pending else 0,
                        position=position)

        row = dict(inputs=dict(rst=rst, valid_in=valid, profile=profile,
                               sample=value, ready_out=ready))
        if i:
            row["before"] = outputs()
        if rst:
            pending.clear()
            position = 0
        else:
            if pending and ready:
                pending.pop()
            if valid and (not pending or not hit):
                if hit:
                    pending.append((position * 1024 + profile * 256 + value) ^ int(invert))
                position = (position + 1) % 256
        yield dict(**row, expect=outputs())
