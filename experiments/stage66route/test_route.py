"""Offline checks for the routing archive and independent timing and package guards."""
from copy import deepcopy
from hashlib import sha256
import unittest

from xdl_tools.coverage import decode
from xdl_tools.project.manifest import digest
from . import BASE, HERE, PCF, PERIODS, SEEDS, sdc
from .audit import CLOCK_NET, RESOURCES, critical, mismatches


class Archive(unittest.TestCase):
    def setUp(self):
        self.result = decode((HERE / "results.json").read_bytes())

    def test_same_map_different_layouts(self):
        baseline = decode((BASE / "results.json").read_bytes())
        self.assertEqual(self.result["mapping"], baseline["maps"]["rtlil"]["artifacts"])
        self.assertEqual(self.result["periods_ns"], PERIODS)
        self.assertEqual(self.result["resources"], RESOURCES)
        seeds = self.result["seeds"]
        self.assertEqual(set(seeds), {f"seed{i}" for i in SEEDS})
        for file in ("design.asc", "design.sdf", "routed.json@YOSYS", "report.json@YOSYS"):
            self.assertEqual(len({record["files"][file] for record in seeds.values()}), len(SEEDS))
        for seed in seeds.values():
            self.assertEqual(seed["files"]["design.sdc"], sha256(sdc(PERIODS).encode()).hexdigest())
            self.assertEqual(seed["files"]["design.pcf"], digest(PCF))
            self.assertEqual(set(seed["paths"]), set(PERIODS))
            self.assertEqual(seed["ram"], "X3/Y5/ram")
            for name, path in seed["paths"].items():
                period = PERIODS[name]
                self.assertEqual(path["target_mhz"] * period, 1000)
                self.assertEqual(round(1e6 / path["achieved_mhz"]), path["delay_ps"])
                self.assertEqual(path["delay_ps"] + path["slack_ps"], 1000 * period)
                self.assertGreater(path["slack_ps"], 0)

    def test_controls(self):
        failures = self.result["controls"]
        self.assertEqual(failures["wrong_mhz"], dict(swapped=dict(tx_clk=50, rx_clk=100),
                                                    missing=dict(tx_clk=100, rx_clk=12)))
        self.assertEqual(failures["wrong_pins"], ["address[0]", "address[1]"])
        paths = failures["violated"]
        self.assertEqual(paths["tx_clk"]["target_mhz"], 1000)
        self.assertEqual(paths["tx_clk"]["slack_ps"], -3414)
        self.assertGreater(paths["rx_clk"]["slack_ps"], 0)


class Guard(unittest.TestCase):
    def test_pin_identity(self):
        sites = {"a[0]": "X1/Y1/io0", "a[1]": "X2/Y2/io1"}
        cells = {k + "$sb_io": dict(type="SB_IO", attributes=dict(NEXTPNR_BEL=v),
                                   connections=dict(PACKAGE_PIN=[i])) for i, (k, v) in enumerate(sites.items())}
        top = dict(ports=dict(a=dict(bits=[0, 1])), cells=cells)
        self.assertEqual(mismatches(top, sites), [])
        self.assertEqual(mismatches(top, {"a[0]": sites["a[1]"], "a[1]": sites["a[0]"]}), sorted(sites))
        with self.assertRaisesRegex(ValueError, "broken pin"):
            mismatches(dict(top, ports=dict(a=dict(bits=[1, 0]))), sites)

    def test_path_continuity_and_delay(self):
        net = CLOCK_NET["tx_clk"]
        cells = dict(src=dict(connections=dict(CLK=[1], O=[2])), dst=dict(connections=dict(CLK=[1], I=[2])))
        top = dict(cells=cells, netnames={net: dict(bits=[1]), "d": dict(bits=[2])})
        a, b = dict(cell="src", port="O"), dict(cell="dst", port="I")
        steps = [{"type": "clk-to-q", "delay": 0.54, "from": a, "to": a},
                 {"type": "routing", "delay": 1.36, "from": a, "to": b, "net": "d"},
                 {"type": "setup", "delay": 0.1, "from": b, "to": b}]
        path = {"from": "posedge " + net, "to": "posedge " + net, "path": steps}
        report = dict(critical_paths=[path], fmax={net: dict(achieved=500, constraint=100)})
        self.assertEqual(critical(top, report, "tx_clk")["slack_ps"], 8000)
        for change, reason in ((dict(net=net), "wrong path net"), (dict(delay=0), "inconsistent maximum"),
                               ({"to": a}, "broken critical path")):
            bad = deepcopy(report)
            bad["critical_paths"][0]["path"][1].update(change)
            with self.assertRaisesRegex(ValueError, reason):
                critical(top, bad, "tx_clk")
        with self.assertRaisesRegex(ValueError, "missing or duplicate"):
            critical(top, dict(report, critical_paths=[path, path]), "tx_clk")
        cells["dst"]["connections"]["CLK"] = [3]
        with self.assertRaisesRegex(ValueError, "wrong endpoint clock"):
            critical(top, report, "tx_clk")
