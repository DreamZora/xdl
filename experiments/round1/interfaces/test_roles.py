"""Generic point-to-point direction tests."""
from dataclasses import replace
from pathlib import Path
import unittest

from . import Pin, connect, load_ports

ROOT = Path(__file__).resolve().parents[3]


class Roles(unittest.TestCase):
    def setUp(self):
        self.left = load_ports(ROOT / "examples/mcu/AxiApb.xum", "bridge")
        self.right = load_ports(ROOT / "examples/mcu/ApbGpio.xum", "gpio")

    def link(self, *changes):
        return connect({"pstrb": "uint[4]"}, {"pready": "bit"}, self.left, self.right, changes)

    def test_override(self):
        replacement = Pin("sel", "out", "uint[4]", "fixture")
        links = self.link(("pstrb", replacement))
        self.assertEqual(links["pstrb"], (replacement, self.right["pstrb"]))
        self.assertEqual(links["pready"], (self.right["pready"], self.left["pready"]))
        for keys in (("absent",), ("pstrb", "pstrb")):
            with self.assertRaisesRegex(ValueError, "unknown or repeated"):
                self.link(*[(k, replacement) for k in keys])
        with self.assertRaisesRegex(ValueError, r"bridge.pprot .*gpio.pstrb"):
            self.link(("pstrb", self.left["pprot"]))

    def test_original_direction_and_width_checked_even_when_overridden(self):
        for pin in (replace(self.right["pstrb"], direction="out"),
                    replace(self.right["pstrb"], kind="uint[3]")):
            self.right["pstrb"] = pin
            with self.assertRaisesRegex(ValueError, r"bridge.pstrb .+AxiApb.xum:\d+:\d+.+gpio.pstrb .+ApbGpio.xum:\d+:\d+"):
                self.link(("pstrb", self.left["pstrb"]))
        del self.right["pstrb"]
        with self.assertRaisesRegex(ValueError, "bridge.pstrb .+missing gpio.pstrb"):
            self.link()

    def test_shape(self):
        for f, r in (({}, {}), ({"a": "bit"}, {"a": "bit"})):
            with self.assertRaisesRegex(ValueError, "shape"):
                connect(f, r, {}, {})
        with self.assertRaisesRegex(ValueError, "duplicate physical"):
            connect({"a": "bit", "b": "bit"}, {}, dict.fromkeys("ab", self.left["psel"]),
                    dict.fromkeys("ab", self.right["pwrite"]))
        self.right["pready"] = replace(self.right["pready"], kind="uint[1]")
        with self.assertRaisesRegex(ValueError, r"expected out bit .+uint\[1\]"):
            self.link()
