"""Independent reference traces for stage 91 verification metadata."""

from .. import composition as pipe


def grant(mode):
    # The turn changes only on a grant. The current requests are visible both
    # before and after each edge, so a successful grant may change the outputs.
    turn = 0

    def outputs():
        if not enabled or not (a or b):
            return dict(take0=0, take1=0)
        pick1 = bool(b and (not a or turn))
        return dict(take0=int(not pick1), take1=int(pick1))

    for i, (rst, enabled, a, b) in enumerate([
        (1, 0, 0, 0), (0, 1, 1, 1), (0, 0, 1, 1), (0, 1, 1, 1),
        (0, 1, 0, 1), (0, 1, 1, 0), (0, 1, 0, 0), (1, 1, 1, 1), (0, 1, 1, 1),
    ]):
        before = outputs() if i else None
        if rst:
            turn = 0
        elif enabled and (a or b):
            turn = int(mode == 1 and before["take0"])
        yield dict(rst=rst, enable=enabled, req0=a, req1=b), before, outputs()


def uart(div):
    # Serial output from complete frames. The byte queue holds two waiting
    # bytes and may accept another when the stop bit finishes on this edge.
    frames, waiting = [], []
    offered = [0x96, 0x1B, 0xE3, 0x45]
    for i in range(40 * div + 8):
        reset = i == 0 or i == 40 * div + 5
        valid = not reset and bool(offered)
        byte = offered[0] if valid else 0
        ready = len(waiting) < 2 or len(frames) <= 1
        before = dict(ready_in=int(ready), tx=frames[0] if frames else 1) if i else None
        if reset:
            waiting.clear()
            frames.clear()
        else:
            if frames:
                frames.pop(0)
            if not frames and waiting:
                payload = waiting.pop(0)
                bits = [0, *((payload >> j) & 1 for j in range(8)), 1]
                frames = [bit for bit in bits for _ in range(div)]
            if valid and ready:
                waiting.append(offered.pop(0))
        after = dict(ready_in=int(len(waiting) < 2 or len(frames) <= 1),
                     tx=frames[0] if frames else 1)
        yield dict(rst=int(reset), valid_in=int(valid), data_in=byte), before, after


def chain(n, w):
    for row, sample in zip(pipe.vectors(w), pipe.expected(n, w)):
        yield row, sample["before"], sample["after"]
