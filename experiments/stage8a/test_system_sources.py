"""Wrong spans and offset mistakes must fail even on syntactically valid cells."""
import unittest

from .system_sources import driver_slice


class Drivers(unittest.TestCase):
    def test_low_bit_loss(self):
        origin = dict(line=143, column=40, end_column=41)
        unit = {"netlists": {"gates": {"wires": {"$data": dict(msb=31, source=origin)}}}}
        lines = [f"connect \\{port} {wire} [{i}]" for i in range(32)
                 for port, wire in (("D", "$data"), ("Q", r"\pending_value"))]
        driver = dict(source=origin, gates=dict(line=1, end_line=len(lines)))

        def check(text):
            return driver_slice(unit, "pending_value", "gates", driver, text)

        text = "\n".join(lines)
        self.assertEqual(check(text), driver["gates"])
        with self.assertRaisesRegex(ValueError, "wrong pending_value D"):
            check(text.replace("$data [1]", "$data [0]"))
        driver["gates"]["end_line"] -= 1
        with self.assertRaisesRegex(ValueError, "wrong pending_value Q"):
            check(text)

    def test_same_type_wrong_driver(self):
        origin = dict(line=283, column=39, end_column=42)
        unit = {"netlists": {"rtlil": {"wires": {"$right": dict(msb=31, source=origin)}}}}
        driver = dict(source=origin, rtlil=dict(line=1))
        text = r"connect \bind_controller_sources $wrong"
        with self.assertRaisesRegex(ValueError, "wrong interrupt source wire"):
            driver_slice(unit, "bind_controller_sources", "rtlil", driver, text)
