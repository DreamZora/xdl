"""Offline checks of the archived events, dependency scope and first mismatches."""
from collections import Counter
import json
from pathlib import Path
import unittest

from .fixtures import ARCHIVE, LAYOUTS
from .projects import UNITS

HERE = Path(__file__).parent
REPORT = json.loads((HERE / "results.json").read_bytes())


class Results(unittest.TestCase):
    def test_historical_events(self):
        self.assertEqual(REPORT["layouts"].keys(), LAYOUTS.keys())
        self.assertEqual(REPORT["events"], 63362)
        count = 0
        for name, layout in REPORT["layouts"].items():
            expected = LAYOUTS[name]["events"]
            self.assertEqual(set(layout["artifacts"]), UNITS)
            self.assertEqual(layout["traces"].keys(), expected.keys())
            self.assertEqual(REPORT["moved"][name], sum(expected.values()))
            for test, trace in layout["traces"].items():
                reference = (ARCHIVE["original"][name.split("/")[1]] if test == "boot"
                             else ARCHIVE["cases"][test])
                self.assertEqual(trace["engine"], "interpreter")
                self.assertEqual(trace["events"], reference["events"])
                self.assertEqual(trace["events"], trace["checked"])
                self.assertEqual(trace["checked"], expected[test])
                count += trace["checked"]
        self.assertEqual(count, REPORT["events"])
        self.assertEqual(REPORT["moved"]["original/switch"], 256)

    def test_switch_and_restore(self):
        self.assertTrue(REPORT["opt_in_same"])
        changes = REPORT["switch"]
        a, b = changes["initial"], changes["selected"]
        self.assertNotEqual(a["trace"], b["trace"])
        self.assertNotEqual(a["lock"], b["lock"])
        self.assertEqual(a["state"], {k: "rebuilt" for k in UNITS})
        self.assertEqual(changes["restored"], {k: "reused" for k in UNITS})
        for unit in UNITS:
            changed = {k for k, v in a["outputs"][unit].items() if v != b["outputs"][unit][k]}
            self.assertEqual(changed, set() if unit == "pipeline" else {"ir", "sv", "v"})
            self.assertEqual(b["state"][unit], "reused" if unit == "pipeline" else "rebuilt")

    def test_failures(self):
        legacy = json.loads((HERE / "legacy.json").read_bytes())
        for mode in ("off", "handoff"):
            self.assertEqual(legacy[mode + "/missing"]["code"], "E_IMAGE")
            self.assertEqual(legacy[mode + "/declared"]["code"], "E_MANIFEST")
        faults = REPORT["switch"]["faults"]
        self.assertEqual(Counter(item["code"] for item in faults.values()),
                         dict(E_INPUT=2, E_LOCK=7, E_IMAGE=3, E_MISMATCH=3))
        for label, signal, event, expected, actual in [
            ("swapped", "probe_ram", 1, 0x3CC3A55A, 0x2437),
            ("valid_wrong_ram", "probe_ram", 1, 0x3CC3A55A, 0x3CC3A55B),
            ("valid_wrong_rom", "probe_rom", 2, 0x27C0006F, 0x800044B7),
        ]:
            self.assertEqual(faults[label], dict(code="E_MISMATCH", signal=signal, event=event,
                                                 expected=expected, actual=actual))
