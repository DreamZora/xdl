"""Hand-calculated landmarks and independent corruptions of the CPU schedule."""
from hashlib import sha256
import unittest

from ..rv32 import contract
from . import cpu


class CoreAxiTests(unittest.TestCase):
    def test_trace_is_continuous_and_stops_at_the_expected_pc(self):
        previous = cpu.IDLE
        rows = list(cpu.vectors())
        for inputs, after, before in rows:
            self.assertEqual(before, previous)
            for port, widths in ((inputs, cpu.INPUTS), (after, cpu.OUTPUTS)):
                self.assertEqual(port.keys(), widths.keys())
                for key, width in widths.items():
                    self.assertTrue(0 <= port[key] < 1 << width)
            previous = after
        summary = cpu.audit(rows)
        self.assertEqual(len(rows), 563)
        self.assertEqual(sum(c["commits"] for c in summary.values()), 44)
        self.assertEqual(sum(c["transactions"] for c in summary.values()), 67)
        self.assertEqual(summary["sum"]["ram_sha256"], sha256(contract.FINAL).hexdigest())
        for name, case in summary.items():
            self.assertEqual(rows[case["start"] - 1][0]["rst"], 1)
            last = rows[case["end"] - 1][1]
            pc, fault = {"sum": (0, 0), "fetch_decerr": (0, 4),
                         "mmio": (0x80000028, 5)}.get(name, (0x8000000C, 5))
            self.assertEqual((last["pc"], last["fault"]), (pc, fault), name)

    def test_x0_read_clear_and_nonissued_branches(self):
        events = cpu.records()
        first = [e for e in events if e["case"] == "mmio"]
        self.assertNotIn(0x8000001C, [e["pc"] for e in first])
        clear = [e for e in first if e["addr"] == cpu.CLEAR]
        self.assertEqual(clear, [dict(case="mmio", op="R", addr=0x1004, pc=0x80000020,
                                      insn=0x0042A003, mask=15, value=0x01232323,
                                      issue=97, accepted=98, completed=106, resp=0)])
        rows = list(cpu.vectors())
        retire = rows[105][1]
        self.assertTrue(retire["retire"])
        self.assertFalse(retire["rd_we"])
        self.assertEqual((retire["rmask"], retire["mem_data"]), (15, 0x01232323))
        self.assertEqual(first[-1]["completed"], 141)
        self.assertEqual(first[-1]["resp"], 2)
        self.assertEqual(rows[140][1]["retire"], 0)
        rejected = [e for e in events if e["accepted"] is None]
        self.assertEqual([(e["case"], e["addr"]) for e in rejected], [("narrow_clear", 0x1005)])
        clocks = cpu.summary()
        self.assertEqual(clocks["mmio"]["clears"], 1)
        self.assertEqual(clocks["narrow_clear"]["image"], 0x123)
        self.assertEqual(clocks["narrow_clear"]["clears"], 0)

    def test_real_beat_scoreboard_rejects_corrupted_samples(self):
        for n, phase, field, value, reason in (
            (98, 2, "arvalid", 0, "sample 106: response"),
            (99, 2, "arvalid", 1, "sample 99: unexpected request"),
            (106, 0, "rdata", 0, "sample 106: response"),
            (107, 2, "retire", 0, "commit 7"),
            (141, 0, "rresp", 0, "sample 141: response"),
        ):
            with self.subTest(n=n, field=field):
                rows = list(cpu.vectors())
                row = list(rows[n-1])
                row[phase] = dict(row[phase], **{field: value})
                rows[n-1] = tuple(row)
                with self.assertRaisesRegex(ValueError, reason):
                    cpu.audit(rows)
