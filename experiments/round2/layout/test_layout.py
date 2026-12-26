import unittest

from . import scratch, tile, window, View


class CoordinateLayout(unittest.TestCase):
    def test_frozen_spans(self):
        for factory, count in [(tile, 37), (window, 13), (scratch, 9)]:
            plan = factory()
            self.assertEqual(len(plan.lines), count)
            self.assertEqual(plan.expand(), plan.path.read_bytes())
            self.assertEqual(sorted(plan.lines), sorted(line for line, _ in plan.origins.values()))

    def test_same_width_miswire(self):
        for factory, line, old, bad, expected in [
            (tile, 62, b"w0", b"w3", r"TileQueue.xdl:62:29 wt0.write"),
            (window, 37, b"previous", b"pixel", r"Window.xdl:37:25 older.write"),
            (scratch, 28, b"rb, 1", b"rb, 2", r"ScratchRam.xdl:28:32 lane\[1\]"),
        ]:
            plan = factory()
            plan.lines[line] = plan.lines[line].replace(old, bad)
            with self.assertRaisesRegex(ValueError, expected + " template:[0-9]+"):
                plan.expand()

    def test_illegal_coordinate(self):
        lane = View("wstrb", (4,), 1, "lsb")
        for index in (-1, 4, "bank", False):
            with self.assertRaisesRegex(ValueError, "wstrb axis 0: expected static"):
                lane.at(index)

    def test_missing_duplicate_and_alias(self):
        plan = window()
        with self.assertRaisesRegex(ValueError, "duplicate Window.xdl:31 recent.read"):
            plan.read("recent", "probe", "x")
        with self.assertRaisesRegex(ValueError, "duplicate Window.xdl:37 older.write"):
            plan.write("older", "x", "pixel", "take")
        with self.assertRaisesRegex(ValueError, "duplicate bank recent"):
            plan.bank("recent", "uint[P] depth W", 21, 32, 37)
        del plan.origins["older.write"]
        with self.assertRaisesRegex(ValueError, "missing older.write"):
            plan.expand()
