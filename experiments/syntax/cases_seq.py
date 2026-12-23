"""Reference traces for sequential primitives. Sample outputs after each edge."""

from itertools import product


def counter(width):
    # Clear outranks enable. Count successful increments since the last clear.
    increments = 0
    for i in range(96):
        rst = int(i in (0, 55, 56))
        clear = int(i in (21, 45, 56, 69, 87))
        enable = int(i % 12 not in (3, 4, 5))
        if rst or clear:
            increments = 0
        else:
            increments += enable
        yield {"rst": rst, "clear": clear, "enable": enable}, {"value": increments % (1 << width)}


def shift(width):
    # Newest accepted bit goes to the LSB. Disabled samples disappear.
    history = ""
    for i, char in enumerate("1011000101111000" * 6):
        rst = int(i in (0, 31, 67))
        enable = int(i % 7 not in (3, 4))
        if rst:
            history = ""
        elif enable:
            history += char
        data = int(history[-width:] or "0", 2)
        yield {"rst": rst, "enable": enable, "serial_in": int(char)}, {"data_out": data}


def pwm(width):
    # A full period contains 2**W samples. Duty >= period means continuously high.
    period = 1 << width
    for duty in (0, 1, period // 2, period - 1, period, 2 * period - 1):
        yield {"rst": 1, "duty": duty}, {"pulse": 0}
        pattern = [1] * min(period, duty) + [0] * max(0, period - duty)
        for pulse in pattern * 2:
            yield {"rst": 0, "duty": duty}, {"pulse": pulse}

    # Duty is sampled every cycle, including across wrap and mid-period reset.
    for i in range(64):
        if i in (0, 17, 38):
            start = i + 1
            yield {"rst": 1, "duty": period}, {"pulse": 0}
        else:
            duty = (i * 3) % (period + 1)
            pulse = int((i - start) % period < duty)
            yield {"rst": 0, "duty": duty}, {"pulse": pulse}


def edge_detect():
    # Every four-sample sequence, reset with both input levels.
    for reset_data, *samples in product((0, 1), repeat=5):
        yield {"rst": 1, "sample_in": reset_data}, {"pulse": 0}
        for pair in zip([0] + samples, samples):
            yield {"rst": 0, "sample_in": pair[1]}, {"pulse": int(pair == (0, 1))}


def cases():
    for name, model, width in (("counter", counter, 4), ("shift", shift, 8), ("pwm", pwm, 3)):
        yield name, {}, list(model(width))
        yield name, {"W": 1}, list(model(1))
    yield "edge_detect", {}, list(edge_detect())
