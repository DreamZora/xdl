"""Generated VALID probes must describe the physical select logic exactly."""
import unittest

from .structure import decode


class Decode(unittest.TestCase):
    def test_copied_select(self):
        def gate(op, y, a, b):
            return dict(type=op, connections=dict(Y=[y], A=[a], B=[b]))
        cells = dict(a=gate("$and", 6, 2, 3), b=gate("$and", 7, 2, 3),
                     c=gate("$and", 8, 4, 6), d=gate("$and", 9, 4, 7))
        expr = decode(dict(cells=cells))
        self.assertEqual(expr(8), expr(9))
        for key, value in (("b", gate("$and", 7, 2, 5)), ("d", gate("$or", 9, 4, 7))):
            changed = decode(dict(cells=cells | {key: value}))
            self.assertNotEqual(changed(8), changed(9))
