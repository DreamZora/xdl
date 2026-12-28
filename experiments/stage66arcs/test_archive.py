"""Archive invariants and isolated checks of SDF scope without an EDA install."""
import json
import unittest

from extensions.ice40.ram import arcs
from .__main__ import ARCHIVE


class TimingArchive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(ARCHIVE.read_text())
        cls.model = cls.data["model"]

    def test_read_and_write_pins(self):
        model = self.model
        self.assertEqual(model["instance"], "history.0.0_RAM")
        self.assertEqual(model["clock_driver"], "$gbuf_rx_clk$SB_IO_IN_$glb_clk")
        self.assertEqual(model["library_sha256"], arcs.DATABASE)
        self.assertEqual(model["sdf"], dict(iopath=16, setuphold=104, default_hold_ps=0,
                                            default_setup_ps=100))
        self.assertEqual(set(model["unused"]), {f"{side}ADDR_{i}" for i in (8, 9, 10) for side in "RW"})
        self.assertEqual(set(model["zero_hold"]), {f"MASK_{i}" for i in range(16)})
        # Maximum setup/hold from the pinned SB_RAM40_4K table, in ps.
        expected = {
            "RE": (1, "98.1884", "84.1615"), "WE": (1, "133.256", "49.0942"),
            "RCLKE": (1, "266.511", "52.6009"), "WCLKE": (1, "266.511", "27.3525"),
            "RADDR": (8, "203.39", "56.1077"), "WADDR": (8, "224.431", "35.0673"),
            "WDATA": (16, "161.31", "35.0673"), "MASK": (16, "273.525", "0"),
        }
        self.assertEqual(model["inputs"].keys(), expected.keys())
        for pin, (width, setup, hold) in expected.items():
            row = model["inputs"][pin]
            self.assertEqual(row["bits"], list(range(width)))
            self.assertEqual(row["clock"], "RCLK" if pin.startswith("R") else "WCLK")
            self.assertEqual((row["setup_ps"][2], row["hold_ps"][2]), (setup, hold))
        self.assertEqual(model["outputs"], {
            "RDATA": dict(bits=list(range(16)), clock="RCLK", clk_to_q_ps=["1725", "1907.49", "2146.12"])
        })

    def test_independent_routes_and_negative_probes(self):
        seeds = self.data["seeds"]
        self.assertEqual(set(seeds), {"41", "42", "43"})
        routes = json.loads((ARCHIVE.parents[1] / "stage66route/results.json").read_text())["seeds"]
        for key in ("routed_portable_sha256", "sdf_sha256"):
            self.assertEqual(len({row[key] for row in seeds.values()}), 3)
        for seed, row in seeds.items():
            files = routes["seed" + seed]["files"]
            self.assertEqual(row["sdf_sha256"], files["design.sdf"])
            self.assertEqual(row["routed_portable_sha256"], files["routed.json@YOSYS"])
            rejected = row["rejected"]
            self.assertEqual(rejected["deleted"], 120)
            names = set(rejected["mutations"])
            self.assertEqual(len(names), 22)
            self.assertTrue(names.issuperset({"read_fall", "duplicate_input", "wrong_clock", "wrong_edge",
                                              "hold", "setup", "library", "clock_driver", "units"}))

    def test_same_check_under_another_cell_does_not_count(self):
        # Reduced example uses the original RE timing defaults and SDF syntax.
        wire = "(INTERCONNECT gb/GLOBAL_BUFFER_OUTPUT r/{pin} (308:308:308) (308:308:308))"
        check = "(SETUPHOLD ({edge} RE) (posedge RCLK) (100:100:100) (0:0:0))"
        rise, fall = (check.format(edge=edge) for edge in ("posedge", "negedge"))
        source = f'''(DELAYFILE (TIMESCALE 1ps)
          (CELL (CELLTYPE "top") (INSTANCE)
            (DELAY (ABSOLUTE {wire.format(pin="RCLK")} {wire.format(pin="WCLK")})))
          (CELL (CELLTYPE "ICESTORM_RAM") (INSTANCE r)
            (DELAY (ABSOLUTE)) (TIMINGCHECK {rise} {fall}))
          (CELL (CELLTYPE "ICESTORM_LC") (INSTANCE other) (TIMINGCHECK {rise})))'''
        inputs = {"RE": self.model["inputs"]["RE"]}
        good = arcs._check_sdf(source, "r", "gb", inputs, {})
        self.assertEqual(good["setuphold"], 2)
        with self.assertRaisesRegex(ValueError, "missing SETUPHOLD"):
            arcs._check_sdf(source.replace(rise, "", 1), "r", "gb", inputs, {})
        with self.assertRaisesRegex(ValueError, "duplicate check"):
            arcs._check_sdf(source.replace(fall, rise), "r", "gb", inputs, {})
        with self.assertRaisesRegex(ValueError, "unbalanced SDF"):
            arcs.sdf_tree(source + ")")
