from unittest import TestCase

from . import TOPS, paths


class PathTests(TestCase):
    def test_topology(self):
        for unit, total in zip(TOPS, (4, 64, 18), strict=True):
            segments = list(paths(unit))
            self.assertEqual(total, len(segments))
            self.assertEqual(total, len(set(segments)))
        banks = set(paths("TileQueue"))
        self.assertIn(("act2[1][31]", "a_tile[119]"), banks)
        self.assertIn(("wt2[1][31]", "b_tile[95]"), banks)

    def test_full_cpu_route(self):
        segments = set(paths("NativeMcu"))
        for slot in (0, 255):
            route = ["board.soc.core.cpu.rhs", "board.soc.core.bridge.payload",
                     "board.soc.fabric.box0.write_data", "board.soc.fabric.word",
                     f"scratch.cells[{slot}]", "scratch.value", "board.soc.fabric.value",
                     "board.soc.core.cpu.result"]
            for a, b in zip(route, route[1:]):
                for bit in (0, 31):
                    self.assertIn((f"{a}[{bit}]", f"{b}[{bit}]"), segments)
