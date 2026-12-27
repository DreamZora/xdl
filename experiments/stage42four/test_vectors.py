from collections import Counter
import unittest

from . import CASES, differences, stimuli, vectors


class Vectors(unittest.TestCase):
    def test_isolated_unknowns(self):
        for args in CASES:
            groups = dict(stimuli(*args))
            self.assertEqual(len(groups), 19 if args[1] == "mask" else 17)
            for name, commands in groups.items():
                fields = [(i, j) for i, pins in enumerate(commands) for j, value in enumerate(pins)
                          if set(value) & set("xz")]
                if "-" not in name:
                    self.assertFalse(fields)
                else:
                    index = dict(re=1, ra=2, we=3, wa=4, data=5, mask=6, rst=0, rst_write=0)
                    self.assertEqual(fields, [(args[2]+2, index[name.split("-")[0]])])

    def test_known_reset_and_startup(self):
        for args in CASES:
            _, raw, ff = vectors(*args)
            self.assertEqual(raw["startup"][12:16], "x0x0" if args[1] == "mask" else "1010")
            self.assertEqual(raw["startup"][-8:-4], "0000")
            self.assertEqual(raw["startup"][12:16], raw["startup"][-4:])
            i = 8*(args[2]+2)
            self.assertEqual(raw["reset"][i:i+24], "111100000000000000001111")
            self.assertEqual(raw["hold"][i:i+16], "1"*16)
            self.assertEqual({k for k in raw if raw[k] != ff[k]}, {"re-x", "re-z"})
            for k in ("re-x", "re-z"):
                changed = differences(raw[k], ff[k])
                self.assertEqual(changed[0], [args[2]+3, "after", "xxxx", "1111"])
                self.assertEqual(Counter(row[1] for row in changed), {"before": 3, "after": 3})

    def test_wrong_trace_shape_is_rejected(self):
        for actual in ("0000000", "0000xxx?", "0000000000000000"):
            with self.assertRaises(ValueError):
                differences("00000000", actual)
