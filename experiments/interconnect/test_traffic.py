"""Protocol and routing controls for the bare fabric's fixed input tables."""
import unittest

from .traffic import _competition, _timing, audit, suite


class Traffic(unittest.TestCase):
    def test_single_and_dual_progress(self):
        for name, order, longest, limit in (
            ("single", ["m0R", "m0W"], 11, 20),
            ("dual", ["m0R", "m1R", "m0W", "m1W"], 31, 40),
            ("moved", ["m0R", "m1R", "m0W", "m1W"], 31, 40),
        ):
            with self.subTest(case=name):
                _, report = suite(name)
                timing = report["competition"]
                self.assertEqual(timing["order"], order * 3)
                self.assertEqual(timing["max_gap"], 10)
                self.assertEqual((timing["max_wait"], timing["rr_bound"]), (longest, limit))

    def test_fixed_delays_second_master_past_round_robin_bound(self):
        _, report = suite("fixed")
        timing = report["competition"]
        self.assertEqual(timing["order"], ["m0R", "m0W"] * 3 + ["m1R", "m1W"] * 3)
        self.assertEqual(timing["waits"][6:8], [61, 71])
        self.assertIsNone(timing["rr_bound"])

    def test_measurement_rejects_late_grant(self):
        rows, _ = suite("dual")
        burst, order = _competition("dual")
        trace = rows[-len(burst):]
        # Extend the first AR stall before READY. No extra transfers.
        for extra, reason in ((1, "grant interval"), (10, "unfair")):
            gap = [trace[4]] * extra
            with self.assertRaisesRegex(ValueError, reason):
                _timing(trace[:4] + gap + trace[4:], order, 2, "rr")

    def test_all_channels_stall_and_both_errors_reach_both_masters(self):
        _, report = suite("dual")
        ports = report["ports"]
        for master in ("m0", "m1"):
            self.assertTrue(all(ports[master]["stalls"].values()))
            self.assertTrue(all(ports[master]["handshake_order"].values()))
            for responses in ports[master]["responses"].values():
                self.assertTrue(responses["00"] and responses["10"] and responses["11"])
        self.assertEqual(ports["m0"]["cancelled"], dict(read=1, write=2))
        self.assertEqual(ports["m1"]["cancelled"], dict(read=0, write=1))
        self.assertEqual(ports["s2"]["cancelled"], dict(read=0, write=1))

    def test_byte_seam_and_relocation(self):
        for name, base in (("dual", 0x1000), ("moved", 0x2000)):
            rows, _ = suite(name)
            for i, addresses in enumerate(({0x80000000, 0x800000FF},
                                           {0x80000100, 0x800001FF}, {base, base+15})):
                prefix = f"s{i}_ar"
                observed = {before[prefix+"addr"] for inputs, _, before in rows
                            if inputs[prefix+"ready"] and before[prefix+"valid"]}
                self.assertEqual(observed, addresses)

    def test_rejects_wrong_owner_payload_alias_and_missing_error(self):
        rows, _ = suite("dual")
        for n, pin, wrong in ((18, "m0_rresp", 0), (21, "s2_awvalid", 1),
                              (24, "s2_wdata", 0xCAFE0002), (30, "m1_bvalid", 1),
                              (34, "s2_awaddr", 0x1000), (69, "m1_rresp", 0),
                              (69, "s0_arvalid", 1)):
            with self.subTest(sample=n, pin=pin):
                trace = rows.copy()
                ins, after, before = trace[n-1]
                trace[n-1] = ins, after, before | {pin: wrong}
                with self.assertRaisesRegex(ValueError, f"sample {n} {pin}:"):
                    audit("dual", trace)
