"""Standard-library checks. The Clang/Icarus replays live in check_native."""

import unittest

from .frontend import compile_source
from .native import cycle_events, pack, unpack
from .native_c import emit, layout
from .verify_rtl import ROOT


def example(name):
    return compile_source((ROOT / "examples" / (name + ".xum")).read_text())


class NativeTests(unittest.TestCase):
    def test_pack_wide_values_and_pin_order(self):
        ports = {"first": 65, "second": 1, "last": 129}
        values = {"last": (1 << 128) + (7 << 64) + 8, "second": 0, "first": (1 << 64) + 5}
        limbs = tuple(layout(ports))
        words = pack(values, ports, limbs, 1)
        self.assertEqual(words, [5, 1, 0, 8, 7, 1])
        self.assertEqual(unpack(words, limbs), values)
        for value in (-1, "x", None, 1 << 65):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "event 2.*first"):
                pack(values | {"first": value}, ports, limbs, 2)
        with self.assertRaisesRegex(ValueError, "expected ports"):
            pack({"first": 1}, ports, limbs, 1)

    def test_cycle_order_and_sampling(self):
        design = example("clocks/falling")
        pins = dict(rst_n=0, enable=1, d=1)
        initial, sampled = {"q": 0}, {"q": 1}
        trace = cycle_events(design, [(pins, initial, sampled),
                                      (pins | {"rst_n": 1}, sampled, initial)])
        self.assertEqual([row["clk"] for row, _ in trace], [1, 0, 1, 1, 0, 1])
        self.assertEqual([q for _, q in trace], [None, initial, None, initial, sampled, None])
        with self.assertRaisesRegex(ValueError, "implicit"):
            cycle_events(design, [(pins | {"clk": 0}, initial)])
        for mode in ("both", "phases", "level", "high", "low"):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "explicit events"):
                cycle_events(example("clocks/" + mode), [])

    def test_target_boundaries(self):
        for name, message in (("clocks/phases", "defined reset"),
                              ("storage/ram", "RAM"),
                              ("storage/event", "channel"),
                              ("storage/async_fifo", "channel")):
            with self.subTest(example=name), self.assertRaisesRegex(ValueError, "E_TARGET.*" + message):
                emit(example(name))
        adder = (ROOT / "examples/adder/next.xum").read_text()
        with self.assertRaisesRegex(ValueError, "E_TARGET.*4096"):
            emit(compile_source(adder, {"W": 4096}))  # Internal carry makes 4097 bits.

    def test_escaped_names_and_deep_expressions(self):
        text = "module switch(in void: bit, out struct: bit) { drive struct = "
        code = emit(compile_source(text + " ^ ".join(["void"] * 1200) + " }"))
        self.assertNotIn("switch", code)
        self.assertEqual(code.count(" ^ "), 1199)
