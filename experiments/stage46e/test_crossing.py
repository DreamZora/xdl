"""Offline contracts for the two directions and their captured measurements."""
import hashlib
import json
import unittest

from experiments.legacy_release import source as v1_source
from ..stage7d.measure import digest
from ..stage8c import FORMATS
from . import CASES, FILES, HERE
from .__main__ import FAULTS, mistakes
from .oracle import Calendar


class CrossingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_text())["cases"]
        cls.expected = {c.name: Calendar(c).run() for c in CASES}

    def test_reset_guard_and_peer_startup(self):
        for c in CASES:
            calendar = Calendar(c)
            calendar.restart()
            for i in range(c.guard + 2):
                calendar.tick(not c.reverse, c.reverse, 1, 1)
                state = calendar.history[-1][1]
                self.assertEqual(state["active"], int(i == c.guard+1))
                self.assertFalse(state["ready"])
            self.assertEqual((calendar.data.pushed, calendar.events.pushed), (0, 0))
            self.assertFalse(any(calendar.add(rst_n=0).values()))

    def test_simultaneous_launch_and_credit(self):
        for c in CASES:
            calendar = Calendar(c)
            calendar.restart()
            calendar.repeat(10, 1, 1)
            for i in range(3):
                calendar.tick(1, 1, int(i == 0), int(i == 0), 1, 1)
                state = calendar.history[-1][1]
                self.assertEqual((state["available"], state["pending"]), (int(i == 2),)*2)
                self.assertEqual((calendar.data.popped, calendar.events.popped), (0, 0))
            for i in range(3):
                calendar.tick(1, 1, 0, 0, 1, 1)
                state = calendar.history[-1][1]
                self.assertEqual((calendar.data.popped, calendar.events.popped), (1, 1))
                self.assertEqual(state["button_ready" if c.reverse else "alarm_ready"], int(i == 2))
                self.assertFalse(state["next_pattern" if c.reverse else "reading"])

    def test_trace_and_power_on(self):
        self.assertEqual(set(self.report), {c.name for c in CASES})
        for c in CASES:
            history, counts = self.expected[c.name]
            result = self.report[c.name]
            self.assertEqual(result["inputs"], counts)
            self.assertEqual(counts["events"], 37447 if c.reverse else 23500)
            for channel in ("fifo", "bridge"):
                n = counts[channel]
                for key in ("cancelled", "blocked_input", "blocked_output", "reset_with_edges"):
                    self.assertGreater(n[key], 0)
                self.assertEqual(n["accepted"], n["delivered"]+n["cancelled"])
            h = hashlib.sha256()
            for pins, outputs in history:
                row = json.dumps(dict(inputs=pins, expect=outputs), separators=(",", ":"))
                h.update((row+"\n").encode())
            for mode in ("library", "inline"):
                sim = result[mode]["simulation"]
                self.assertEqual(sim["events_sha256"], h.hexdigest())
                self.assertEqual(sim["initial_unknown_bits"], sum(c.outputs.values()))
                for key in ("implicit", "orc"):
                    self.assertIn("E_TARGET:", sim[key])

    def test_bound_sources_and_cost(self):
        for c in CASES:
            result = self.report[c.name]
            hw = result["library"]["hardware"]
            self.assertEqual(result["inline"]["hardware"], hw)
            self.assertEqual(set(hw), set(FORMATS))
            for row in hw.values():
                self.assertEqual(row["raw_async"], 16 + 4*c.depth.bit_length())
                self.assertEqual(row["mapped_async"], row["raw_async"] - 4)
                self.assertEqual(row["flops"], 63 if c.reverse else 106)
            for mode in ("library", "inline"):
                build = result[mode]["build"]
                source = (HERE if mode == "library" else HERE/"reference")/(c.name+".xum")
                sources = {source.name: digest(source)}
                if mode == "library":
                    sources.update({str(p): digest(v1_source(p)) for p in FILES})
                self.assertEqual(build["sources"], sources)
                self.assertEqual(set(build["outputs"]), set(FORMATS))
                self.assertEqual(len(build["paths"]), 4 if mode == "library" else 1)

    def test_diagnostics_and_first_failure(self):
        for c in CASES:
            result = self.report[c.name]
            invalid = result["invalid"]
            self.assertEqual(set(invalid), set(mistakes(c)) | {"unbound"})
            self.assertIn("E_IMPORT:", invalid["unbound"])
            for label, (_, _, _, code) in mistakes(c).items():
                self.assertIn(code+":", invalid[label])
            self.assertEqual(set(result["faults"]), set(FAULTS))
            for name, (_, _, *targets) in FAULTS.items():
                fault = result["faults"][name]
                n, pin, want, got = targets[c.reverse]
                pins, outputs = self.expected[c.name][0][n-1]
                self.assertEqual(outputs[pin], want)
                self.assertEqual(fault["simulation"]["inputs"], pins)
                self.assertIn(f"E_MISMATCH: event {n} signal={pin} expected={want} actual={got}",
                              fault["simulation"]["first"])
                values = [n, pin, want, got]
                self.assertEqual(fault["hardware"],
                                 {f: dict(before=values, after=values) for f in FORMATS})
