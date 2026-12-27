import unittest

from ...conv.feed import beats
from ...conv.reference import fixtures
from .model import Engine, FINISH, IDLE
from .vectors import IDLE as QUIET, audit, suite


class TestEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.starts = suite()

    def test_input_words(self):
        for case in fixtures():
            start = self.starts[case.name]
            job = self.rows[start:start+FINISH]
            accepted = [p for _, _, p in job if p["beat_valid"] and p["beat_ready"]]
            for p, beat in zip(accepted, beats(case), strict=True):
                for pin, addresses, raw in (("a_word", beat.a_addr, case.pixels),
                                             ("b_word", beat.b_addr, case.weights)):
                    expected = bytes(0 if i is None else raw[i] & 255 for i in addresses)
                    self.assertEqual(p[pin].to_bytes(4, "little"), expected)
            for _, post, pre in job:
                if pre["beat_valid"] and not pre["beat_ready"]:
                    for key in ("a_word", "b_word", "beat_valid"):
                        self.assertEqual(post[key], pre[key])

    def test_clear_and_reset(self):
        e = Engine()
        with self.assertRaisesRegex(ValueError, "reset"):
            e.step(QUIET)
        e.step(dict(QUIET, rst=1))
        with self.assertRaisesRegex(ValueError, "pixels"):
            e.step(dict(QUIET, clear=1))
        for start in self.starts.values():
            self.assertEqual(self.rows[start-1][1], IDLE)
        last = self.starts["last_write"] + FINISH-1
        pins, post, pre = self.rows[last]
        self.assertTrue(pins["rst"] and pre["store"])
        self.assertEqual(pre["store_index"], 174)
        self.assertEqual(post, IDLE)
        self.assertEqual(self.rows[self.starts["probe"]-1][2]["store"], 0)

    def test_readback_and_damage(self):
        reports = audit(self.rows, self.starts)
        self.assertEqual(reports["no_reload"], reports["mixed"])
        for offset, fault, reason in ((136, {"store_index": 1}, "duplicated"),
                                      (FINISH, {"store_sum": 0}, "differs"),
                                      (FINISH+1, {"value": 123}, "readback")):
            index = self.starts["mixed"] + offset-1
            rows = self.rows.copy()
            pins, post, pre = rows[index]
            rows[index] = pins, post, pre | fault
            with self.assertRaisesRegex(ValueError, reason):
                audit(rows, self.starts)
