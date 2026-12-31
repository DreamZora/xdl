"""LLJIT execution, isolation and rejection tests. Requires libLLVM."""

import unittest

from . import compile_ir
from .lljit import Kernel


def swap():
    # Two registers with distinct initial values prove simultaneous updates.
    return {
        "format": "xumi-ir-v1", "variant": "next", "latch": None, "sync_level": {},
        "domains": {"d": {"clock": "clk", "edge": "rising",
                          "reset": {"signal": "rst", "mode": "sync", "active_high": True,
                                    "priority": "before_update", "release_stages": 0}}},
        "signals": {
            "clk": dict(role="input", type="clock", width=1),
            "rst": dict(role="input", type="bit", width=1),
            "a": dict(role="register", width=1, reset_value=0, next=3),
            "b": dict(role="register", width=1, reset_value=1, next=2),
            "x": dict(role="output", width=1, drive=2),
            "y": dict(role="output", width=1, drive=3),
        },
        "nodes": [
            dict(id=0, args=[], width=1, op="const", value=0),
            dict(id=1, args=[], width=1, op="const", value=1),
            dict(id=2, args=[], width=1, op="ref", signal="a"),
            dict(id=3, args=[], width=1, op="ref", signal="b"),
        ],
    }


class OrcTests(unittest.TestCase):
    def test_atomic_updates_reset_and_restart(self):
        a = dict(x=0, y=1)
        b = dict(x=1, y=0)
        with compile_ir(swap()) as model:
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "assert reset"):
                    model.step(dict(rst=0))
                self.assertEqual(model.step(dict(rst=1)), (None, a))
                self.assertEqual(model.step(dict(rst=0)), (a, b))
                self.assertEqual(model.step(dict(rst=0)), (b, a))
                self.assertEqual(model.step(dict(rst=1)), (a, a))
                model.restart()
        model.close()
        with self.assertRaisesRegex(RuntimeError, "closed"):
            model.step(dict(rst=1))

    def test_reject_inputs_before_advancing(self):
        with compile_ir(swap()) as model:
            model.step(dict(rst=1))
            for inputs in ({}, dict(rst=1, clk=0), dict(rst=2), dict(rst=False)):
                with self.assertRaises(ValueError):
                    model.step(inputs)
            self.assertEqual(model.step(dict(rst=0)), (dict(x=0, y=1), dict(x=1, y=0)))

    def test_reject_unsupported_graphs(self):
        for change in (
            lambda g: g.update(latch={"gate": "en"}),
            lambda g: g["domains"]["d"].update(edge="both"),
            lambda g: g["domains"]["d"]["reset"].update(mode="async"),
            lambda g: g["nodes"][0].update(width=129),
            lambda g: g["nodes"][1].update(op="unknown"),
            lambda g: g["signals"]["a"].update(next=-1),
        ):
            graph = swap()
            change(graph)
            with self.assertRaises(ValueError):
                compile_ir(graph)

    def test_invalid_llvm_does_not_abort(self):
        with self.assertRaises(ValueError):
            Kernel("invalid")
        with self.assertRaises(ValueError):
            Kernel("define void @xumi_step() { %x = add i1 %x, 1 ret void }")


if __name__ == "__main__":
    unittest.main()
