"""Independent contracts for the two callers. No JSON declaration or generated RTL is read."""

from itertools import product

from ..stage13.cases import Case


def decoder(name):
    if name == "AudioMode":
        width, actions, illegal = 2, [0, 1, 2, 0], {3}
    elif name == "QueueOp":
        width, actions, illegal = 3, [0, 1, 2, 0, 0, 0, 0, 3], {0, 3, 5}
    else:
        raise ValueError(name)
    vectors = [(dict(code=code), dict(value=value, invalid=int(code in illegal)))
               for code, value in enumerate(actions)]
    return Case(name, {}, dict(code=width), dict(value=2, invalid=1), vectors)


def audio():
    # Two directed edges put the wrong-polarity mutation at a fixed observation.
    sequence = [(1, 1, 3, 93), (0, 1, 2, 1), (0, 0, 3, 0), (0, 1, 3, 31),
                (0, 1, 1, 82), (0, 0, 0, 0), (1, 1, 3, 0)]
    sequence.extend((0, en, mode, x) for en, mode, x in product(range(2), range(4), range(256)))
    vectors = []
    data = error = 0
    for reset, enable, mode, pcm in sequence:
        old = dict(sample_out=data, fault=error)
        pins = dict(rst=reset, enable=enable, mode=mode, pcm=pcm)
        if reset:
            data = error = 0
        elif enable:
            data = [0, pcm, -pcm % 256, 0][mode]
            error |= int(mode == 3)
        vectors.append((pins, dict(sample_out=data, fault=error), old))
    return Case("AudioGate", {}, dict(clk=1, rst=1, enable=1, mode=2, pcm=8),
                dict(sample_out=8, fault=1), vectors, 9)


def queue():
    sequence = [(1, 1, 5), (0, 1, 1), (0, 1, 3), (0, 0, 1), (1, 1, 1)]
    for initial, event, enable in product(range(6), range(8), range(2)):
        sequence += [(1, 1, 1)] + [(0, 1, 1)] * initial + [(0, enable, event)]
    vectors = []
    slots = error = 0
    for reset, enable, event in sequence:
        old = dict(slots=slots, fault=error)
        pins = dict(rst=reset, enable=enable, event_code=event)
        error = 0
        if reset:
            slots = 0
        elif enable:
            if event == 7:
                slots = 0
            else:
                slots = max(0, min(5, slots + {1: 1, 2: -1}.get(event, 0)))
                error = int(event not in {1, 2, 4, 6})
        vectors.append((pins, dict(slots=slots, fault=error), old))
    return Case("QueueMeter", {}, dict(clk=1, rst=1, enable=1, event_code=3),
                dict(slots=3, fault=1), vectors, 4)
