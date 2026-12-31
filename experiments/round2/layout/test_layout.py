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


class DynamicCoverage(unittest.TestCase):
    def test_old_head_and_fourth_bank_mask(self):
        # The independent oracle supplies expected pin values. The full command
        # checks the corresponding before/after samples on generated Xumi.
        from ...conv.oracle import corpus
        rows, _ = corpus()
        collisions = []
        tails = 0
        for i, row in enumerate(rows, 1):
            before = row["before"]
            if row["inputs"]["rst"] or not before["launch"]:
                continue
            if before["rd_mask"] == 7:
                tails += 1
                for r in range(4):
                    self.assertEqual((before["a_tile"] >> (32 * r + 24)) & 255, 0)
                self.assertEqual(before["b_tile"] >> 96, 0)
            if (before["wr_slot"] == before["rd_slot"]
                    and before["wr_mask"] & before["rd_mask"]):
                collisions.append(i)
        self.assertEqual((len(collisions), tails), (376, 55))
        self.assertIn(168, collisions)
        old = rows[167]["before"]
        new = rows[167]["inputs"]
        self.assertEqual((old["wr_slot"], old["wr_mask"], old["rd_mask"]), (1, 1, 15))
        column = sum(((old["a_tile"] >> (32 * r)) & 255) << (8 * r) for r in range(4))
        self.assertEqual((column, old["b_tile"] & 0xffffffff), (0x9db27be2, 0xf00df2fe))
        self.assertEqual((new["a_in"], new["b_in"]), (0xba69e986, 0xf3f5f508))
