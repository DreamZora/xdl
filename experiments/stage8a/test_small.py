"""Pin the proof inputs and reject malformed but parseable direct outputs."""
import unittest

from ..syntax.frontend import compile_source
from . import small


class Inventory(unittest.TestCase):
    def test_common_and_sizing_are_separate(self):
        cases = small.inventory()
        self.assertEqual(len({name for name, _, _ in cases}), 14)
        self.assertEqual(len(cases), 36)
        self.assertEqual(sum(len(v) for _, _, v in cases), 3746)
        self.assertEqual(sum(len(v) for _, _, v in small.nested()), 190)

    def test_only_common_cell_families(self):
        small.check_cells("gates", {"$_MUX_": 1, "$_SDFF_PP1_": 2})
        small.check_cells("rtlil", ["$mux", "$add", "$sdff"])
        for target, invalid in (("gates", "$_UNLISTED_"), ("gates", "$_SDFF_PN0_"),
                                ("gates", "$mux"), ("rtlil", "$_MUX_"), ("rtlil", "$mem_v2")):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "unsupported"):
                small.check_cells(target, [invalid])

    def test_state_count_and_single_bit_pins(self):
        design = compile_source(small.source("counter"), {"W": 1})
        ports = {name: dict(direction="input", bits=[i]) for i, name in enumerate(design.inputs)}
        ports["value"] = dict(direction="output", bits=[4])
        cell = dict(type="$_SDFF_PP0_", connections=dict(Q=[4]))
        modules = dict(Counter=dict(ports=ports, cells=dict(count=cell)))
        self.assertEqual(small.structure("gates", design, modules)["state_bits"], 1)
        cell["connections"]["D"] = [1, 2]
        with self.assertRaisesRegex(ValueError, "multi-bit gate"):
            small.structure("gates", design, modules)
        modules["Counter"]["cells"].clear()
        with self.assertRaisesRegex(ValueError, "1 register bits, got 0"):
            small.structure("gates", design, modules)
