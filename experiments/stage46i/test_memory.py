"""Check directed edge behavior, coverage, controls and archived measurements offline."""
import json
import unittest

from experiments.legacy_release import source as v1_source
from ..stage7d.measure import digest
from ..stage8b.storage.oracle import Case as Ram
from ..stage8b.storage.rtl import bits
from ..stage8c import FORMATS
from . import CASES, EXAMPLES, FILES, HERE, LIB, LINE, ROUTE
from .__main__ import mistakes
from .oracle import actions, generate


class BankTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_text())
        cls.results = cls.data["cases"]
        cls.oracle = {c.top: generate(c) for c in CASES}

    def test_partial_collision_and_reset(self):
        for c in CASES:
            rows, counts = self.oracle[c.top]
            self.assertEqual(self.results[c.top]["inputs"], counts)
            values = [bits(row["after"][c.pin], c.width) for row in rows[:10]]
            self.assertEqual(values[1], "x"*c.width)
            self.assertEqual(values[2:4], ["xxxxxxxx", "x0x0x1x1"] if c == LINE else
                             ["x0x1x0x0x1x1"]*2)
            self.assertEqual(values[5], values[6])
            self.assertEqual(values[7:9], ["0"*c.width, "1"*c.width])
            self.assertEqual(values[9], "x0x0x1x1" if c == LINE else "0"*12)

    def test_coverage(self):
        for c in CASES:
            for r in (c.low-1, c.low):
                masks = {m for rst, re, a, we, b, _, m in actions(c)
                         if not rst and re and we and r == a == b}
                self.assertEqual(masks, set(range(c.full+1)))
        rows, counts = self.oracle[ROUTE.top]
        self.assertEqual(len({(row["inputs"]["destination"], row["inputs"]["slot"]) for row in rows}), 64)
        for key in ("different_banks", "write_while_held", "different_rows"):
            self.assertGreater(counts[key], 0)
        config = self.data["components"]
        self.assertEqual(config["decoder_inputs"], sum(2 << (l+h-1).bit_length()
                                                        for l in range(1, 9) for h in range(1, 9)))
        for c in CASES:
            for w, d in ((1, 1), (8, 3), (17, 8)):
                ram = Ram(c.mode, w, d)
                self.assertEqual(config["ram"][ram.name], len(ram.rows()))

    def test_actual_sources_and_engine(self):
        for c in CASES:
            for mode in ("inline", "first", "library"):
                result = self.results[c.top][mode]
                folder = HERE/"reference" if mode == "inline" else EXAMPLES
                source = folder/(c.top+".xum")
                expected = {source.name: digest(source)}
                if mode != "inline":
                    expected.update({str(f): digest(v1_source(f)) for f in FILES})
                if mode == "first":
                    expected[str(LIB/"XBankSplit.xum")] = digest(HERE/"reference/XBankSplit.xum")
                self.assertEqual(result["build"]["sources"], expected)
                self.assertEqual(set(result["build"]["outputs"]), set(FORMATS))
                self.assertEqual(result["simulation"]["events"], 2*len(self.oracle[c.top][0]))
                self.assertIn("E_TARGET: LLVM ORC does not support memory", result["simulation"]["orc"])
                self.assertIn("E_UNINITIALIZED: sample 2", result["simulation"]["implicit"])

    def test_ports_and_costs(self):
        for c in CASES:
            result = self.results[c.top]
            for fmt in FORMATS:
                before, first, final = (result[k]["hardware"][fmt] for k in ("inline", "first", "library"))
                self.assertEqual(final["raw"], before["raw"])
                self.assertEqual(final["raw"], first["raw"])
                raw = final["raw"]
                self.assertEqual(raw["read_and_selector_bits"], c.width*2+2)
                self.assertEqual(raw["storage_flops"], c.width*c.depth if fmt == "gates" else 0)
                expected = [] if fmt == "gates" else [
                    dict(depth=d, enables=c.width, width=c.width, reads=1, writes=1)
                    for d in sorted((c.low, c.high))]
                self.assertEqual(raw["banks"], expected)
                self.assertEqual(final["mapped"]["flops"], c.width*(c.depth+2)+2)
                for k in ("flops", "combinational", "depth"):
                    self.assertLessEqual(final["mapped"][k], before["mapped"][k])
                if c == ROUTE:
                    self.assertGreater(first["mapped"]["combinational"], before["mapped"]["combinational"])

    def test_faults_and_rejection(self):
        codes = dict(width="E_TYPE", depth="E_RAM", extra_write="E_RAM", extra_read="E_RAM",
                     zero_bank="E_PARAM", unbound="E_IMPORT")
        for c in CASES:
            result = self.results[c.top]
            self.assertEqual(set(result["invalid"]), set(codes))
            for name, code in codes.items():
                self.assertIn(code+":", result["invalid"][name])
            self.assertEqual(set(result["faults"]), set(mistakes(c)))
            for key, (_, _, _, error) in mistakes(c).items():
                n, phase, pin, want, got = error
                self.assertNotEqual(want, got)
                q = self.oracle[c.top][0][n-1][phase][pin]
                self.assertEqual(bits(q, c.ports[1][pin]), want)
                pair = dict(raw=list(error), mapped=list(error))
                self.assertEqual(result["faults"][key],
                                 dict(interpreter=list(error), hardware=dict.fromkeys(FORMATS, pair)))
