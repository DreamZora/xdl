"""The experimental binder only substitutes complete, locally declared types."""
import unittest

from .specialize import SOURCE, render, specialize


class Specialization(unittest.TestCase):
    def test_default_and_named_type_keep_scope_and_line_numbers(self):
        source = SOURCE.read_text()
        self.assertEqual(render(), render("Pair"))
        for t in ("Pair", "Mark", "Flags"):
            emitted = render(t)
            self.assertIn(f"out chosen: {t}, out frame: uint[$packed_width({t}) + K]", emitted)
            self.assertEqual(emitted.splitlines()[10:], source.splitlines()[10:])
            self.assertIn(f"let item: {t} = take_b ? b : a", emitted)

    def test_closed_set_and_no_token_injection(self):
        for bad in ("bit", "uint[8]", "link.Pair", "Clock", "Pair, K=1", ""):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "E_TYPE_BIND"):
                render(bad)
        source = SOURCE.read_text()
        for old, new, code in (
            ("type = Pair", "type = Unknown", "E_TYPE_BIND"),
            ("payload) + extra", "payload) - extra", "E_TYPE_FN"),
            ("widened(T, K)", "widened(T, 0)", "E_TYPE_ARGS"),
            ("drive chosen = item", "drive chosen = T", "E_TYPE_USE"),
            ("struct Flags", "struct PAIR", "E_TYPE_SET"),
            ("upper: uint[5]", "upper: Flags", "E_TYPE_SET"),
        ):
            with self.subTest(old=old), self.assertRaisesRegex(ValueError, code):
                specialize(source.replace(old, new), "Mark")
