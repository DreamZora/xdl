"""Pin the baseline and the sign of resource changes without a compiler."""
import unittest

from .report import baseline, delta, review
from .runner import stage_bits


class Comparison(unittest.TestCase):
    def test_stage_flops(self):
        cells = {"a": dict(type="$_DFF_P_", connections={"Q": [31]}),
                 "b": dict(type="$_DFF_P_", connections={"Q": [38]})}
        prefix = "board.soc.core.cpu."
        nets = {prefix+"offered_pc": dict(bits=[31, "0", 38, 31]),
                prefix+"phase": dict(bits=[39])}
        self.assertEqual(stage_bits(dict(netnames=nets, cells=cells)),
                         dict(offered_pc=2, phase=0, killed=0, arbitrate=0))

    def test_synthesized_delta(self):
        old = baseline()["projects"]["axi/poll"]["v"]
        new = dict(mapped=dict(cells=old["mapped"]["cells"]+1, flops=old["mapped"]["flops"]-2),
                   logic=dict(depth=old["logic"]["depth"]+8,
                              combinational=old["logic"]["combinational"]+3))
        self.assertEqual(delta(old, new), dict(cells=1, flops=-2, depth=8, combinational=3))

    def test_smoke_is_not_complete(self):
        with self.assertRaisesRegex(ValueError, "six firmware"):
            review(dict(projects={"axi/irq": {}}))
