"""Recheck coverage and independently audit the rounding and queue oracles."""
import unittest
from fractions import Fraction

from . import HERE, POINTS, WIDE, expected, mutate, pins, rows


class OracleTests(unittest.TestCase):
    def test_signed_quotients_and_selected_bits(self):
        for w, f, _ in (*POINTS, WIDE):
            for sample in rows(w, f, 1):
                ins = sample['inputs']
                x = ins['data_in']
                signed = x if x < 1 << (w - 1) else x - (1 << w)
                real = Fraction(signed, 1 << f)
                width = w - f + 1
                rounded = round(real) & ((1 << width) - 1)
                merged = sum((1 << i) & (rounded if ins['mask'] >> i & 1 else ins['prior'])
                             for i in range(width))
                self.assertEqual(pins(x, ins['prior'], ins['mask'], w, f),
                                 dict(rounded=rounded, inexact=int(real.denominator != 1),
                                      merged=merged, changed=int(merged != ins['prior'])))

    def test_enable_reset_and_bubbles(self):
        for point in (*POINTS, WIDE):
            sequence = list(rows(*point))
            sent = []
            lost = held = delivered = bubbles = 0
            for row in sequence:
                ins = row['inputs']
                if ins['rst']:
                    lost += any(word is not None for word in sent[-point[2]:])
                    sent.clear()
                elif ins['advance']:
                    sent.append(row['expect']['merged'] if ins['valid_in'] else None)
                elif row['before']['valid_out']:
                    held += 1
                word = sent[-point[2]] if len(sent) >= point[2] else None
                self.assertEqual(row['expect']['valid_out'], int(word is not None))
                self.assertEqual(row['expect']['data_out'], word or 0)
                if ins['advance'] and len(sent) >= point[2]:
                    delivered += word is not None
                    bubbles += word is None
            self.assertTrue(min(lost, held, delivered, bubbles) > 0)
            self.assertIsNone(expected(sequence, 'interpreter')[0]['before'])
        src = (HERE / 'Blend.xdl').read_text()
        self.assertNotEqual(mutate(src), src)
