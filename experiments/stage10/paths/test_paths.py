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

    def test_empty_checks_and_stale_report(self):
        from .sta import readback

        log = ("INPUT current\nCLOCK clk 10.000000\nclk 10.00 0.00 5.00\n"
               "REG g1\nRISE g1\nCHECK g1/Q g1/D min\nMISSING\nEND 1\n")
        expected = {("a[0]", "a[0]", "min"): ("g1/Q", "g1/D")}
        self.assertEqual(readback(log, "current", {"g1"}, expected), ({}, {}))
        for bad in [log.replace("current", "stale"), log.replace("g1/D", "g2/D"),
                    log.replace("RISE g1", "RISE g2"), log.replace("5.00", "4.50"),
                    log.removesuffix("END 1\n")]:
            with self.assertRaises(ValueError):
                readback(bad, "current", {"g1"}, expected)

    def test_omitted_and_wrong_edge_budgets(self):
        from . import BUSES
        from .sta import constraints

        budgets = [dict(port=name, direction=direction, width=width, clock="clk",
                        edge="rising", min_ns="1/10", max_ns="1/5")
                   for name, (direction, width) in BUSES.items()]
        clock = dict(port="clk", bit=0, period_ns="10", rise_ns="0", fall_ns="5")
        timing = dict(format="xumi-timing-v1", instance="TileQueue", scenario="default",
                      clocks=[clock], clock_bindings=[], io_budgets=budgets, exceptions=[],
                      unconstrained_io=[], unconstrained_clocks=[])
        self.assertEqual(len(constraints("TileQueue", timing).splitlines()), 641)
        for bad in [budgets[1:], budgets+[budgets[0]], budgets[1:]+[dict(budgets[0], edge="falling")]]:
            with self.assertRaises(ValueError):
                constraints("TileQueue", dict(timing, io_budgets=bad))
