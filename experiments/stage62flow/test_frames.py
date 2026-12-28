"""Offline oracle and artifact checks for parameterized packet boundaries."""
from hashlib import sha256
import json
import unittest

from . import events
from .__main__ import FLOW, FORMS, HERE, LIB, READ, digest


class Frames(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_bytes())
        cls.cases = cls.report["cases"]

    def test_sources_and_stalls(self):
        tools = self.report["tools"]
        self.assertEqual((tools["delay"], tools["library"], tools["bench"]),
                         (digest(LIB.with_name("XDelay.xdl")), digest(LIB), digest(HERE / "bench.v")))
        self.assertEqual([(r["form"], r["depth"]) for r in self.cases],
                         [(f, n) for f in FORMS for n in range(1, 5)])
        for row in self.cases:
            self.assertEqual(row["source"], digest(FLOW / row["form"] / "FrameTags.xdl"))
            trace, counters = events(row["depth"])
            self.assertEqual(trace[0][1], "xxxxxxx")
            self.assertEqual(trace[1][1], "1000000")
            self.assertEqual(row["events"], len(trace))
            self.assertEqual(row["trace"], sha256("".join(p for _, p in trace).encode()).hexdigest())
            self.assertEqual(row["inputs"], counters)
            for name in ("blocked", "bubbles", "wraps", "cancelled", "reset_stalled"):
                self.assertGreater(counters[name], 0)
            self.assertEqual(counters["delivered"] + counters["cancelled"], counters["accepted"])

    def test_expanded_and_synthesized(self):
        for row in self.cases:
            n, mode, ir = row["depth"], row["form"], row["inventory"]
            self.assertEqual(ir["state_bits"], 4 + 6 * (4 if mode == "explicit" else n))
            self.assertEqual(ir["state_bits"], sum(ir["registers"].values()))
            self.assertEqual(len(ir["instances"]), dict(explicit=0, packed=1, generated=n)[mode])
            self.assertEqual(ir["definitions"], 1 if mode == "explicit" else 2)
            self.assertEqual(row["fault"]["first_event"], [58, 82, 86, 90][n-1])
            self.assertGreater(row["fault"]["changes"], 0)
            self.assertEqual(set(row["exports"]), set(READ))
            self.assertEqual(row["last_only"] is not None, mode == "generated")
            for fmt in READ:
                actual = row["exports"][fmt]
                self.assertEqual(actual["ff"], 4 + 6*n)
                self.assertEqual(actual["logic"], 15 + (5*(n-1) if mode == "generated" else 0))
                if mode == "generated":
                    internal = row["last_only"][fmt]
                    self.assertEqual((internal["ff"], internal["logic"]), (4 + 6*n, 15))
