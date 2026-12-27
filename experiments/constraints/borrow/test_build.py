"""Guard the physical mapping even if the tool can still link the design."""

from copy import deepcopy
import unittest

from .build import check_pins


class Binding(unittest.TestCase):
    def test_mapping(self):
        module = dict(ports={name: dict(direction="output" if name == "q" else "input", bits=[i])
                             for i, name in enumerate(("gate", "d", "q"), 2)},
                      cells=dict(slot0=dict(type="sg13g2_dllrq_1",
                                            connections=dict(GATE_N=[2], D=[3], Q=[4], RESET_B=["1"]))))
        check_pins("low", module, True)
        for cell in ("sg13g2_dlhq_1", "sg13g2_dfrbpq_1"):
            damaged = deepcopy(module)
            damaged["cells"]["slot0"]["type"] = cell
            with self.assertRaisesRegex(ValueError, "expected sg13g2_dllrq_1"):
                check_pins("low", damaged, True)
        for key, value in (("GATE_N", [3]), ("RESET_B", ["0"]), ("D", [4])):
            damaged = deepcopy(module)
            damaged["cells"]["slot0"]["connections"][key] = value
            with self.assertRaisesRegex(ValueError, "slot0"):
                check_pins("low", damaged, True)
        module["cells"]["slot0"] = dict(type="$dlatch", parameters=dict(EN_POLARITY="0", WIDTH="1"),
                                        connections=dict(EN=[2], D=[3], Q=[4]))
        check_pins("low", module, False)
        with self.assertRaisesRegex(ValueError, "high latch"):
            check_pins("high", module, False)


if __name__ == "__main__":
    unittest.main()
