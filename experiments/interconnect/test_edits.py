"""Independent checks on the S session's edge and failure contracts."""
import unittest

from ..axi_lite.protocol import check
from .edits import ACTIVE, reads, verify


class EditsTests(unittest.TestCase):
    def test_reads_have_one_reply_per_master(self):
        for first in (0, 1):
            rows = reads(value=42, first=first)
            for owner in (0, 1):
                prefix = f"m{owner}_"

                def select(record):
                    return {k[len(prefix):]: v for k, v in record.items() if k.startswith(prefix)}

                port = [(dict(select(pins), rst=pins["rst"]), select(after),
                         select(before) if before else None) for pins, after, before in rows]
                self.assertEqual(check(port)["handshakes"], dict(aw=0, w=0, b=0, ar=1, r=1))
                data = [(n, pre["rdata"]) for n, (_, _, pre) in enumerate(port, 1)
                        if pre and pre["rvalid"]]
                self.assertEqual(data, [(6 if owner == first else 10, 42)])

    def test_size_change_alters_both_error_and_delivery_edge(self):
        for count, expected in ((47, [(4, 3), (6, 3)]), (48, [(6, 0), (8, 3)]),
                                (49, [(6, 0), (10, 0)])):
            rows = reads(banks=(47, 48), count=count)
            received = [(n, pre[port + "rresp"]) for n, (_, _, pre) in enumerate(rows, 1)
                        for port in ("m0_", "m1_") if pre and pre[port + "rvalid"]]
            self.assertEqual(received, expected)

    def test_failure_must_point_at_first_bad_word(self):
        d = dict(code="E_MISMATCH", event=dict(index=5, phase="after", signal="m0_rdata",
                                               expected=0, actual=42))
        reply = dict(ok=False, diagnostic=d, trace=[{}] * 4)
        verify("stale_expected", "E_MISMATCH", reply)
        d["event"]["signal"] = "m1_rdata"
        with self.assertRaisesRegex(ValueError, "wrong first deviation"):
            verify("stale_expected", "E_MISMATCH", reply)

    def test_repair_requires_reusing_plan(self):
        reply = dict(ok=True, rebuilt=[], reused=sorted(ACTIVE), timing_rebound=False, plan_reused=False)
        with self.assertRaisesRegex(ValueError, "invalid cache"):
            verify("repair_leaf", set(), reply)
