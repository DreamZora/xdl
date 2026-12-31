import unittest
from pathlib import Path

from .bind import bind

SOURCE = (Path(__file__).parent / "templates/buffer.xum.in").read_text()


class BinderTests(unittest.TestCase):
    def test_only_local_opaque_values(self):
        for name, zero in [("Sample", "Sample(value = 0, alarm = 0)"),
                           ("Opcode", "Opcode.Hold"), ("uint[17]", "0")]:
            text = bind(SOURCE, name)
            self.assertIn(f"reg front: {name} = {zero}", text)
            self.assertEqual(len(text.splitlines()), len(SOURCE.splitlines()))
            self.assertNotIn("Labels", text)
        for bad in ("zero(T)", "../Opcode", "sample", "Sample, T=Labels", "uint[0]"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "E_BIND"):
                bind(SOURCE, bad)

    def test_ambiguous_resets_and_layouts(self):
        for old, new, code in [
            ("enum Opcode", "enum SAMPLE", "E_LAYOUT"),
            ("enum Opcode", "enum U7", "E_LAYOUT"),
            ("alarm: bit", "alarm: Opcode", "E_LAYOUT"),
            ("zero(T)", "encode(T)", "E_USE"),
        ]:
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, code):
                bind(SOURCE.replace(old, new), "Sample")

    def test_pruning_and_width(self):
        self.assertEqual(bind(SOURCE, "Opcode"), bind(SOURCE.replace("uint[3]", "uint[4]"), "Opcode"))
        sample = SOURCE.replace("uint[2]", "uint[$packed_width(T)]") + "// T: zero(T)"
        self.assertIn("uint[$packed_width(Opcode)]", bind(sample, "Opcode"))
        self.assertIn("// T: zero(T)", bind(sample, "Opcode"))
