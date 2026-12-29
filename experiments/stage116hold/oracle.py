"""Expected pin values, using independent sample slots and a code permutation."""
from itertools import product
from random import Random

WIDTHS = (1, 5, 13)
FAULTS = ('reverse', 'missing', 'duplicate', 'signedness', 'swap_payload', 'swap_return')


def meter(width):
    random = Random(6166 + width)
    empty = (0, 0, 0)
    slots = [None, None]
    held = None
    for i in range(267):
        reset = i in (0, 32, 129, 130, 262)
        ready = int(i >= 262 or (i % 17 >= 5 and random.randrange(4) != 0))
        alarm = random.randrange(2)
        if held is None and i < 260 and random.randrange(5):
            held = (random.randrange(8), random.getrandbits(width), random.getrandbits(width))
        label, value, bias = held if held is not None else (6, 1, 0)
        inputs = dict(rst=int(reset), feed_valid=int(held is not None), feed_label=label,
                      feed_value=value, feed_bias=bias, view_ready=ready, view_alarm=alarm)

        def sample():
            out_label, out_value, out_bias = slots[1] or empty
            return dict(feed_ready=int(ready or None in slots), feed_alarm=alarm,
                        view_valid=int(slots[1] is not None), view_label=out_label,
                        view_value=out_value, view_bias=out_bias)

        row = dict(inputs=inputs)
        if i:
            row["before"] = sample()
        if reset:
            slots = [None, None]
            held = None
        else:
            if ready or slots[1] is None:
                slots[1], slots[0] = slots[0], None
            if slots[0] is None:
                slots[0], held = held, None
        row["expect"] = sample()
        yield row
    assert slots == [None, None]


def router():
    for code, mask in product(range(16), range(256)):
        blue = (code * 3 + mask + 5) % 16
        rv, rm, bv, bm, ma, mr, sa, sr = [(mask >> i) & 1 for i in range(8)]
        upper, lower = divmod(code, 4)
        yield dict(inputs=dict(red_code=code, red_valid=rv, red_marker=rm,
                               blue_code=blue, blue_valid=bv, blue_marker=bm,
                               main_ack=ma, main_reject=mr, spare_ack=sa, spare_reject=sr),
                   expect=dict(main_code=blue, main_valid=bv, main_marker=bm,
                               spare_code=4*lower+upper, spare_valid=rv, spare_marker=rm,
                               red_ack=sa, red_reject=sr, blue_ack=ma, blue_reject=mr))
