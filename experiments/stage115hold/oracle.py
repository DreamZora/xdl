"""Two independent integer models, neither using the compiler's type layout."""
from random import Random

from experiments.constant_math.hold.fixtures import Case, clock


def dispatch(swapped=False):
    # ready is internal; expose occupancy and data only. Each upstream
    # producer retains its value until the corresponding ticket is accepted.
    rows = []
    prng = Random(11015)
    queued = [[], [], []]
    offers = [None] * 3
    totals = [[0, 0, 0] for _ in queued]  # accepted, delivered, cancelled
    lanes = ("west", "east", "event")
    for n in range(524):
        rst = int(n in (0, 37, 279, 409))
        pins = {"rst": rst}
        for i, lane in enumerate(lanes):
            if offers[i] is None and n < 520 and (n < 9 or prng.randrange(5) != 0):
                offers[i] = (n + i * 3) % 8
            ready = int(n >= 520 or (n < 7 and i != n % 3) or prng.randint(0, 1))
            pins["v_" + lane] = int(offers[i] is not None)
            pins["d_" + lane] = (offers[i] if offers[i] is not None else prng.randrange(8))
            pins["r_" + lane] = ready
        data = {}
        for i, lane in enumerate(lanes):
            q = queued[i]
            if rst:
                totals[i][2] += len(q)
                q.clear()
                offers[i] = None
            else:
                if pins["r_" + lane] and q:
                    totals[i][1] += 1
                    q.pop(0)
                if not q and offers[i] is not None:
                    totals[i][0] += 1
                    q.append(pins["d_east"] if swapped and i == 0 else offers[i])
                    offers[i] = None
            data["ok_" + lane] = int(bool(q))
            data["q_" + lane] = q[0] if q else 0
        clock(rows, pins, data)
    assert all(not q for q in queued)
    assert all(a == d + c and c > 0 for a, d, c in totals)
    return Case("dispatch", {}, {}, {k: 3 if k.startswith("d_") else 1 for k in pins},
                {k: 3 if k.startswith("q_") else 1 for k in data}, {}, rows), totals


def panel(original=False):
    rows = []
    screen = [0, 0]
    undo = [0, 0]
    rand = Random(11545)
    for i in range(512):
        op = (i + 1) % 8
        pins = dict(rst=int(i % 71 == 0), erase=op >> 2, save=(op >> 1) & 1, back=op & 1,
                    style=rand.randrange(8), cue=rand.randrange(8))
        if pins["rst"] or (not original and pins["erase"]):
            screen, undo = [0, 0], [0, 0]
        elif pins["save"]:
            undo, screen = screen, [pins["style"], pins["cue"]]
        elif not original and pins["back"]:
            screen, undo = undo, screen
        clock(rows, pins, dict(layout_out=screen[0], tone_out=screen[1]))
    return Case("panel", {}, {}, dict(rst=1, erase=1, save=1, back=1, style=3, cue=3),
                dict(layout_out=3, tone_out=3), {}, rows)


def undo_checks():
    """Post-submission controls: each pair is tested with non-vacuous back pulses."""
    rows = []
    clear = (0, 0)

    def sample(value, *, rst=0, erase=0, save=0, back=0, d=clear):
        clock(rows, dict(rst=rst, erase=erase, save=save, back=back, style=d[0], cue=d[1]),
              dict(layout_out=value[0], tone_out=value[1]))

    for i in range(64):
        a = (i // 8, i % 8)
        b = ((i // 8 + 1) % 8, (i % 8 + 3) % 8)
        sample(clear, rst=1, save=1, d=b)
        sample(a, save=1, d=a)
        sample(b, save=1, back=1, d=b)
        sample(b, d=a)
        sample(a, back=1)
        sample(b, back=1)
        sample(clear, erase=1, save=1, back=1, d=a)
        sample(clear, back=1)
        sample(b, save=1, d=b)
        sample(a, save=1, d=a)
        sample(clear, rst=1, save=1, back=1, d=b)
        sample(clear, back=1)

    return Case("panel", {}, {}, dict(rst=1, erase=1, save=1, back=1, style=3, cue=3),
                dict(layout_out=3, tone_out=3), {}, rows)
