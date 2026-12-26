from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..full.oracle import vectors
from ..replay import TARGETS
from . import manifest, materialize
from .hardware import reset_value, prepare
from .oracle import events, workload


class Readback(unittest.TestCase):
    def setUp(self):
        self.module = dict(ports=dict(clk=dict(bits=[2]), rst=dict(bits=[3])),
                           cells=dict(mux=dict(type="$mux", connections=dict(
                               S=[3], Y=[9, 10], B=["1", "0"]))))

    def test_reset_sources(self):
        cases = [
            ("sv", "$dff", dict(CLK=[2], D=[9, 10]), dict(CLK_POLARITY="1")),
            ("rtlil", "$sdff", dict(CLK=[2], SRST=[3]),
             dict(CLK_POLARITY="1", SRST_POLARITY="1", SRST_VALUE="01")),
            ("gates", "$_SDFF_PP1_", dict(C=[2], R=[3]), {}),
        ]
        for target, kind, pins, params in cases:
            cell = dict(type=kind, connections=pins, parameters=params)
            self.assertEqual(reset_value(self.module, cell, target), 1)
            for pin in ("rst", "clk"):
                broken = deepcopy(self.module)
                broken["ports"][pin]["bits"] = [77]
                with self.assertRaises(ValueError):
                    reset_value(broken, cell, target)

    def test_wrong_polarity(self):
        cell = dict(type="$_SDFF_PN1_", connections=dict(C=[2], R=[3]), parameters={})
        with self.assertRaises(ValueError):
            reset_value(self.module, cell, "gates")

    def test_bad_stimulus(self):
        rows = list(events())[:2]
        rows[1]["inputs"]["a_in"] = 1 << 128
        with TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            prepare(Path(tmp), rows)

    def test_archive(self):
        result = json.loads(Path(__file__).with_name("results.json").read_text())
        rows = list(events())
        with TemporaryDirectory() as tmp:
            materialize(Path(tmp))
            self.assertEqual(result["sources"], manifest(Path(tmp)))
        self.assertEqual(result["coverage"], workload(rows))
        for key, items in (("n2", list(vectors())), ("explicit", rows)):
            text = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in items)
            self.assertEqual(result[key]["vectors_sha256"], sha256(text.encode()).hexdigest())
            self.assertEqual(result[key]["matched"], len(items))
        self.assertEqual(result["implicit"]["edges"], 870)
        self.assertEqual(set(result["hardware"]), set(TARGETS))
        traces = set()
        for entry in result["hardware"].values():
            for phase, bits in (("raw", 1551), ("mapped", 1550)):
                self.assertEqual(entry[phase]["state_bits"], bits)
                self.assertEqual(entry[phase]["events"], len(rows)-1)
                traces.add(entry[phase]["trace_sha256"])
        self.assertEqual(len(traces), 1)
