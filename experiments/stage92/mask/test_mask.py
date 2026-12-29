"""Verify ternary enumeration independently with whole-word completions."""

from itertools import product
from unittest import TestCase

from . import expected, words


def possibilities(word):
    for bits in product(*["01" if b == "x" else b for b in word]):
        yield int("".join(bits), 2)


def consensus(values):
    return "".join(bit[0] if len(set(bit)) == 1 else "x" for bit in zip(*values, strict=True))


class MaskTests(TestCase):
    def test_all_two_bit_completions(self):
        cases = list(words(2))
        self.assertEqual(len(set(cases)), 3**6)
        for args in cases:
            results = set()
            for a, b, m in product(*map(possibilities, args)):
                out = (a & ~m) | (b & m)
                results.add(f"{out:02b}{int(out != a)}")
            got = expected(*args)
            self.assertEqual(got["merged"] + got["changed"], consensus(results), args)

    def test_selected_prior_and_changed_are_separate(self):
        self.assertEqual(expected("x", "1", "1"), dict(merged="1", changed="x"))
        self.assertEqual(expected("1", "1", "x"), dict(merged="1", changed="0"))
        self.assertEqual(expected("0x", "11", "11"), dict(merged="11", changed="1"))
        self.assertEqual(expected("1x", "x0", "00"), dict(merged="1x", changed="0"))
