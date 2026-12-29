"""Independent oracle and inputs for the candidate standard-library assembly."""
from pathlib import Path
from random import Random


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = '601edc18d7797ce8086a593086b0c197fa95315d7f978517cdc372470e66e1eb'
MEMBERS = {'numeric': 'XRoundEven', 'bits': 'XMaskMerge', 'queues': 'XDelay'}
POINTS = ((10, 3, 2), (10, 3, 1), (10, 3, 4), (11, 3, 4), (11, 4, 4), (2, 1, 1))
WIDE = (129, 3, 1)


def pins(value, prior, mask, w, f):
    """Signed nearest quotient via magnitudes and a nonnegative remainder."""
    signed = value - (1 << w) if value >= 1 << (w - 1) else value
    scale = 1 << f
    quotient, rest = divmod(abs(signed), scale)
    if rest * 2 > scale or (rest * 2 == scale and quotient % 2):
        quotient += 1
    rounded = (-quotient if signed < 0 else quotient) % (1 << (w - f + 1))
    merged = (prior & ~mask) | (mask & rounded)
    return dict(rounded=rounded, inexact=int(rest != 0), merged=merged, changed=int(merged != prior))


def rows(w, f, n):
    rng = Random(92)
    scale, max_input, max_mask = 1 << f, 1 << (w - 1), (1 << (w - f + 1)) - 1
    half = scale >> 1
    items = [0, max_input - 1, -max_input, -half, half, -scale - half, scale + half,
             half + 1, -half - 1, half - 1, -half + 1]
    slots = [None] * n
    for i in range(64):
        word = items[i] % (1 << w) if i < len(items) else rng.getrandbits(w)
        prior, mask = rng.getrandbits(w - f + 1), rng.getrandbits(w - f + 1)
        if i % 4 < 2:
            mask = (0, max_mask)[i % 4]
        live = pins(word, prior, mask, w, f)
        inputs = dict(rst=int(i in {0, 17, 34}), advance=int(i % 8 not in {1, 2, 6}),
                      valid_in=int(i % 7 != 5), data_in=word, prior=prior, mask=mask)

        def sample():
            return dict(live, valid_out=int(slots[0] is not None), data_out=slots[0] or 0)

        before = sample()
        if inputs['rst']:
            slots = [None] * n
        elif inputs['advance']:
            slots = slots[1:] + [live['merged'] if inputs['valid_in'] else None]
        row = dict(inputs=inputs, expect=sample())
        if i:
            row['before'] = before
        yield row


def expected(samples, engine):
    return [dict(before=row.get('before'), after=row['expect'], sample=i)
            for i, row in enumerate(samples, 1)] + [
        dict(status='ok', checked=len(samples), samples=len(samples), engine=engine)]


def mutate(source):
    original = 'valid_in = valid_in'
    if source.count(original) != 1:
        raise ValueError("Blend instance changed")
    return source.replace(original, 'valid_in = advance')
