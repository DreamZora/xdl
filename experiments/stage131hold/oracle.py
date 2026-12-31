"""Pin-level reference, independent of Xumi layouts and generated instances."""

from random import Random


def writes(total):
    full = (1 << total) - 1
    yield 1, 1, 37, full
    yield 0, 1, 14, 9 << 16
    for code in (37, 51, 14):
        for i in range(total):
            yield 0, 1, code, 1 << i
        yield 0, 1, code, full
        yield 0, 0, code, 0
        yield 0, 1, code, full
    for code in range(64):
        yield 0, 1, code, full ^ (code * 0x113)
    rng = Random(131)
    for i in range(256):
        yield int(i in (40, 119)), rng.randrange(2), rng.choice((37, 51, 14, 3)), rng.getrandbits(total)


def partition(top, edited=False):
    named = top == "journal"
    sizes = {37: 3, 51: 5, 14: 3} if named or not edited else {37: 3, 51: 4, 14: 5}
    total = 2 * sum(sizes.values())
    inputs = dict(clk=1, rst=1, we=1, zone=6)
    outputs = dict(image=total)
    if named:
        inputs.update(c37=3, r37=3, c51=5, r51=5, c14=3, r14=3)
        outputs.update(faults=3)
    else:
        inputs.update(words=total)
    held = {k: (0, 0) for k in sizes}

    def snapshot():
        word = 0
        for key in reversed(sizes):
            command, response = held[key]
            for item in (response, command):
                word = (word << sizes[key]) | item
        result = dict(image=word)
        if named:
            faults = [held[37][1] >> 2, held[51][1] >> 4,
                      held[14][1] & 1 if edited else held[14][1] >> 2]
            result["faults"] = sum(f << i for i, f in enumerate(faults))
        return result

    rows = []
    for reset, write, code, value in writes(total):
        pins = dict(rst=reset, we=write, zone=code)
        row = dict(inputs=pins)
        if rows:
            row["before"] = snapshot()
        if not named:
            pins["words"] = value
        for key, bits in sizes.items():
            value, command = divmod(value, 1 << bits)
            value, response = divmod(value, 1 << bits)
            if named:
                pins[f"c{key}"], pins[f"r{key}"] = command, response
            if reset:
                held[key] = 0, 0
            elif write and code == key:
                held[key] = command, response
        row["expect"] = snapshot()
        rows.append(row)
    return inputs, outputs, rows


def calibrate(edited=False):
    inputs = dict(clk=1, rst=1, chosen=2, program_both=1, tune_only=1, drop_pair=1,
                  alpha=5, fine=3, limits=7, curve=5)
    outputs = dict(view_a=8, view_b=12)
    rng = Random(13104)
    slots = [[0, 0], [0, 0]]

    def snapshot():
        return dict(view_a=slots[0][0] + 32 * slots[0][1],
                    view_b=slots[1][0] + 128 * slots[1][1])

    rows = []
    for _ in range(4):
        flags = list(range(64))
        rng.shuffle(flags)
        for ctrl in flags:
            for code in (7, ctrl):
                pins = dict(rst=code >> 5, chosen=code & 3, program_both=(code >> 2) & 1,
                            tune_only=(code >> 3) & 1, drop_pair=(code >> 4) & 1,
                            alpha=rng.randrange(32), fine=rng.randrange(8),
                            limits=rng.randrange(128), curve=rng.randrange(32))
                row = dict(inputs=pins)
                if rows:
                    row["before"] = snapshot()
                else:
                    pins["rst"] = 1
                for i, (body, trim) in enumerate((("alpha", "fine"), ("limits", "curve"))):
                    if pins["rst"]:
                        slots[i] = [0, 0]
                    elif pins["chosen"] & (1 << i):
                        if edited and pins["drop_pair"]:
                            slots[i] = [0, 0]
                        elif edited and pins["tune_only"]:
                            slots[i][1] = pins[trim]
                        elif pins["program_both"]:
                            slots[i] = [pins[body], pins[trim]]
                row["expect"] = snapshot()
                rows.append(row)
    return inputs, outputs, rows


def gauge(edited=False):
    bits, masks = ((11, {5: 3, 7: 28, 2: 96, 6: 1920}) if edited else
                   (7, {2: 3, 6: 28, 5: 96}))
    values = [0, (1 << bits) - 1, *[1 << i for i in range(bits)]]
    rows = [dict(inputs=dict(code=code, marks=word), expect=dict(lit=word & masks.get(code, 0)))
            for code in range(8) for word in values]
    return dict(code=3, marks=bits), dict(lit=bits), rows
