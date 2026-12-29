"""Offline evidence invariants. Run the CLI separately to exercise the actual executables."""

import json
import unittest

from .__main__ import ARCHIVE, fixture_digest, identities, reject, vectors, verify_trace
from .cases import cases
from .replay import testbench


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.expected = list(cases())
        cls.evidence = json.loads(ARCHIVE.read_text())
        cls.designs = cls.evidence["designs"]

    def test_matrix(self):
        self.assertEqual(identities(), self.evidence["identity"])
        self.assertEqual(len(self.expected), 17)
        self.assertEqual(sum(c["events"] for c in self.designs), 254)
        self.assertEqual(sum(len(c["replayed"]) * c["events"] for c in self.designs), 1000)
        for case, record in zip(self.expected, self.designs, strict=True):
            self.assertEqual(record["name"], case.name)
            self.assertEqual(record["fixture_sha256"], fixture_digest(case))
            self.assertEqual(record["events"], len(case.events))
            if case.name == "both":
                self.assertEqual(set(record["replayed"]), {"v-behavioral", "sv-behavioral"})
                for fmt in ("v", "sv", "rtlil", "gates"):
                    self.assertIn("E_TARGET: dual-edge", record[fmt])
            else:
                self.assertEqual(set(record["replayed"]), {"v", "sv", "rtlil", "gates"})
            for mode in ("interpreter", "orc"):
                if case.samples and (mode == "interpreter" or case.name in ("rising", "falling")):
                    self.assertEqual(record[mode], len(case.samples))
                else:
                    self.assertIn("E_TARGET:", record[mode])
        self.assertEqual(len(self.evidence["rejected_ir"]), 9)
        self.assertEqual(self.evidence["timing"]["dual"]["sta"], "not_run")
        self.assertEqual(self.evidence["timing"]["dual"]["clock_relations"], "unverified")

    def test_partial_mask_and_wrong_engine(self):
        case = next(c for c in self.expected if c.name == "read_old")
        _, expected = vectors(case, True)
        self.assertEqual(expected[5]["q"], {"known": 15, "value": 5})
        rows = [{"event": n, "after": q} for n, q in enumerate(expected, 1)]
        rows.append({"events": 17, "checked": 17, "engine": "interpreter", "status": "ok"})

        def check():
            verify_trace(case, "\n".join(map(json.dumps, rows)), True)

        check()
        rows[5]["after"]["q"]["known"] = 255
        self.assertRaises(ValueError, check)
        rows[5]["after"]["q"]["known"] = 15
        rows[-1]["engine"] = "orc"
        self.assertRaises(ValueError, check)

    def test_invalid_location_and_wrong_failure(self):
        error = "case.xdl:10:4: E_RAM: duplicate write (end column 8)\n"
        self.assertEqual(reject(error, "E_RAM", "duplicate"), error.strip())
        self.assertRaises(ValueError, reject, error.replace(":4:", ":8:"), "E_RAM", "duplicate")
        self.assertRaises(ValueError, reject, error, "E_CHANNEL", "duplicate")

    def test_clock_groups(self):
        case = next(c for c in self.expected if c.name == "async_fifo")
        tb = testbench(case)
        self.assertEqual(tb.count("#0 {clk_src,clk_dst} ="), len(case.events))
        self.assertEqual(tb.count("$display"), len(case.events))
        phases = next(c for c in self.expected if c.name == "phases")
        self.assertLess(testbench(phases).index("clk = 0; #1;"), testbench(phases).index("b = 1;"))
