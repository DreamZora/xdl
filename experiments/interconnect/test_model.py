"""Directed pin-level examples for the independent transaction model."""
import unittest

from .model import Fabric


class FabricTest(unittest.TestCase):
    def setUp(self):
        self.bus = Fabric(2, [(0x1000, 16), (0x80000000, 256)])
        self.idle = dict.fromkeys(self.bus.inputs, 0)

    def tick(self, **pins):
        return self.bus.step(self.idle | pins)[1]

    def test_split_writes_keep_their_original_owner(self):
        self.tick(m0_awvalid=1, m0_awaddr=0x1004, m0_awprot=6,
                  m1_wvalid=1, m1_wdata=0xCAFE, m1_wstrb=3)
        self.assertIsNone(self.bus.grant())
        self.tick(m0_wvalid=1, m0_wdata=0xAB00, m0_wstrb=2,
                  m1_awvalid=1, m1_awaddr=0x80000004)
        self.assertEqual(self.bus.grant(), (0, True, 0x1004))
        out = self.tick()
        self.assertEqual((out["s0_awaddr"], out["s0_awprot"], out["s0_wdata"], out["s0_wstrb"]),
                         (0x1004, 6, 0xAB00, 2))
        # Downstream accepts W first. The next AW from m0 must remain blocked.
        later = dict(m0_awvalid=1, m0_awaddr=0x1008)
        out = self.tick(s0_wready=1, **later)
        self.assertEqual((out["s0_wvalid"], out["s0_wdata"], out["s0_awvalid"],
                          out["s0_awaddr"], out["s0_bready"]), (0, 0, 1, 0x1004, 0))
        self.assertTrue(self.tick(s0_awready=1, **later)["s0_bready"])
        out = self.tick(s0_bvalid=1, s0_bresp=2, **later)
        self.assertEqual((out["m0_bvalid"], out["m0_bresp"], out["m1_bvalid"]), (1, 2, 0))
        self.assertEqual(self.tick(m1_bready=1, **later), out)
        out = self.tick(m0_bready=1, **later)
        self.assertEqual((out["m0_awready"], out["m0_wready"], out["m0_bvalid"]), (1, 1, 0))
        self.assertEqual(self.bus.grant(), (1, True, 0x80000004))
        out = self.tick(**later)
        self.assertEqual((out["s1_awaddr"], out["s1_wdata"], out["s1_wstrb"]),
                         (0x80000004, 0xCAFE, 3))

    def test_byte_boundaries_and_read_fault_snapshot(self):
        bus = Fabric(1, [(0xFFFFFFF0, 16), (0x1000, 16)])
        idle = dict.fromkeys(bus.inputs, 0)
        for addr, target in ((0x0FFF, None), (0x1000, 1), (0x100F, 1),
                             (0x1010, None), (0xFFFFFFFF, 0), (0, None)):
            bus.step(dict(idle, m0_arvalid=1, m0_araddr=addr, m0_arprot=5))
            _, out, old = bus.step(idle)
            self.assertFalse(old["m0_arready"])
            if target is None:
                self.assertTrue(all(not v for p, v in out.items() if p.startswith("s")))
                self.assertEqual((out["m0_rvalid"], out["m0_rresp"], out["m0_rdata"]), (1, 3, 0))
            else:
                s = f"s{target}_"
                self.assertEqual((out[s+"arvalid"], out[s+"araddr"], out[s+"arprot"]), (1, addr, 5))
                self.assertFalse(out[f"s{1-target}_arvalid"])
                bus.step(idle | {s+"arready": 1})
                # An incorrectly selected target's response cannot end this job.
                _, wait, _ = bus.step(idle | {f"s{1-target}_rvalid": 1})
                self.assertEqual((wait[s+"rready"], wait["m0_rvalid"]), (1, 0))
                _, out, _ = bus.step(idle | {s+"rvalid": 1, s+"rresp": 2, s+"rdata": 0xCAFE})
                self.assertEqual((out["m0_rvalid"], out["m0_rresp"], out["m0_rdata"]), (1, 2, 0xCAFE))
            self.assertEqual(bus.step(idle)[1], out)
            self.assertTrue(bus.step(dict(idle, m0_rready=1))[1]["m0_arready"])

    def test_master_policy_survives_stalls(self):
        for mode, order in (("rr", [0, 1, 0, 1]), ("fixed", [0, 0, 1, 1])):
            bus = Fabric(2, [(0x1000, 16)], mode)
            idle = dict.fromkeys(bus.inputs, 0)
            bus.step(dict(idle, m0_arvalid=1, m0_awvalid=1, m0_wvalid=1,
                          m1_arvalid=1, m1_awvalid=1, m1_wvalid=1))
            for i, owner in enumerate(order):
                write = owner in order[:i]
                self.assertEqual(bus.grant(), (owner, write, 0))
                out = bus.step(idle)[1]
                channel = "b" if write else "r"
                self.assertEqual(out[f"m{owner}_{channel}resp"], 3)
                self.assertEqual(bus.step(idle)[1], out)
                self.assertIsNone(bus.grant())
                bus.step(idle | {f"m{owner}_{channel}ready": 1})
            self.assertIsNone(bus.grant())

    def test_new_read_does_not_bypass_pending_write_on_local_tie(self):
        self.tick(m0_arvalid=1, m0_awvalid=1, m0_wvalid=1, m1_arvalid=1)
        self.assertEqual(self.bus.grant(), (0, False, 0))
        self.tick()
        self.tick(m0_rready=1)
        self.assertEqual(self.bus.grant(), (1, False, 0))
        self.tick(m0_arvalid=1, m0_araddr=4)
        self.tick(m1_rready=1)
        self.assertEqual(self.bus.grant(), (0, True, 0))
        self.tick()
        self.tick(m0_bready=1)
        self.assertEqual(self.bus.grant(), (0, False, 4))

    def test_reset_cancels_each_stage_and_restores_initial_turn(self):
        startup = self.bus.outputs()
        sequence = [dict(m0_awvalid=1, m0_awaddr=0x1000, m1_wvalid=1),
                    dict(m0_wvalid=1, m1_arvalid=1), {}, dict(s0_awready=1),
                    dict(s0_wready=1), dict(s0_bvalid=1)]
        for length in range(1, len(sequence) + 1):
            for pins in sequence[:length]:
                self.tick(**pins)
            self.assertEqual(self.tick(rst=1, m0_bready=1, m1_arvalid=1), startup)
            self.assertEqual(self.tick(), startup)
            self.assertIsNone(self.bus.grant())
            self.tick(m0_arvalid=1, m1_arvalid=1)
            self.assertEqual(self.bus.grant(), (0, False, 0))
            self.tick(rst=1)

    def test_contract_rejects_incomplete_pin_maps_and_aliases(self):
        with self.assertRaisesRegex(ValueError, "m1_arvalid"):
            self.bus.step({k: v for k, v in self.idle.items() if k != "m1_arvalid"})
        for windows in ([], [(0, 0)], [(0xFFFF_FFF0, 32)], [(32, 16), (0, 64)]):
            with self.assertRaises(ValueError):
                Fabric(1, windows)
