"""Pin independent word boundaries and the first observable carry failure."""

import unittest

from .widths import WIDTHS, cases, verify_events, word_vectors


class Widths(unittest.TestCase):
    def test_graph_and_vector_inventory(self):
        self.assertEqual(WIDTHS, (1, 31, 32, 33, 63, 64, 65, 127, 128, 129, 257))
        for w in WIDTHS:
            word, sizing = cases(w)
            self.assertEqual(max(word.outputs.values()), w)
            self.assertEqual(max(sizing.outputs.values()), 2*w + 1)
            self.assertEqual((len(word.vectors), len(sizing.vectors)), (4, 8) if w == 1 else (49, 50))
            # A carry into the top bit survives concatenation, while the
            # wrapped subtraction occupies the low W bits.
            mask = (1 << w) - 1
            out = next(y for i, y in sizing.vectors if i == dict(a=mask, b=1, choose=1))
            self.assertEqual(out["joined"], (1 << (2*w)) + mask - 1)
            self.assertEqual(out["selected"], mask)

    def test_signed_and_unsigned_boundaries(self):
        for w in WIDTHS:
            pins = {(i["a"], i["b"]): y for i, y in word_vectors(w)}
            half = 1 << (w - 1)
            mask = 2 * half - 1
            self.assertEqual(pins[half, half], dict(wrapped=0, diff=0, carry=1, sign_bit=0,
                                                    overflow=1, signed_lt=0))
            self.assertEqual(pins[0, 1]["diff"], mask)
            self.assertEqual(pins[mask, 0]["signed_lt"], 1)
            if w > 1:
                self.assertEqual(pins[half - 1, 1]["overflow"], 1)
                self.assertEqual(pins[mask, 1]["overflow"], 0)

    def test_event_validation_checks_the_wire_result(self):
        case, _ = cases(1)
        wrong = '{"event":1,"after":{}}'
        for rows, error in ((1, "completion"), (len(case.vectors)+1, "event 1")):
            with self.assertRaisesRegex(ValueError, error):
                verify_events(case, "\n".join([wrong]*rows))

    def test_first_bad_carry(self):
        index, inputs = next((n, i) for n, (i, y) in enumerate(word_vectors(64), 1) if y["carry"])
        self.assertEqual((index, inputs), (14, dict(a=1, b=(1 << 64) - 1)))
