"""The two phase registers must be disjoint and resolve to real Q pins."""
import unittest

from .system_fsm import counts


class Phase(unittest.TestCase):
    def test_other_bits_and_aliasing(self):
        mod = dict(netnames={"bridge.phase": dict(bits=[2, 3]),
                             "soc.core.cpu.phase": dict(bits=[4, 5, 6])},
                   cells={str(i): dict(type="$_SDFF_PP0_", connections=dict(Q=[i]))
                          for i in range(2, 10)})
        self.assertEqual(counts(mod)["other"], 3)
        for bits in ([2, 5, 6], [4, 4, 6], [4, 5, "0"]):
            mod["netnames"]["soc.core.cpu.phase"]["bits"] = bits
            with self.assertRaisesRegex(ValueError, "missing or shared"):
                counts(mod)
