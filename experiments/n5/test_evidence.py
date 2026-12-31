"""Offline checks on the archive, generated small cases and independent guardrails."""
from collections import Counter
import json
from pathlib import Path
import unittest

from .build import FIXTURE
from .audit import select
from .inputs import mutate
from .overlay import one
from .reference import FEATURE_SIZE, feature_offset
from .units import FAULTS
from .vectors import captured, directed, MODULES, INTERFACE, EXPECTED

HERE = Path(__file__).parent


def archive(name):
    return json.loads((HERE/(name+".json")).read_text())


class Evidence(unittest.TestCase):
    def test_pairs(self):
        results = archive("results")
        ok, fail = (results["models"][key] for key in ("fpga", "obs"))
        self.assertTrue(ok["matched"])
        self.assertFalse(fail["matched"])
        self.assertEqual(ok["output"]["crc"], "3d870ff3")
        self.assertEqual(fail["output"]["mismatches"], 939)
        self.assertEqual(fail["stages"]["first_cacc"]["tick"], 56904)
        for label, count in (("extended", 7), ("fetched", 10)):
            entry = results["integrations"][label]
            self.assertEqual(entry["paired"], ok["paired"])
            self.assertEqual(len(set(entry["modules"])), count)
            self.assertTrue(set(entry["modules"]) <= set(results["sv"]))
        self.assertEqual(set(results["sv"]), set(MODULES.values()) | {"N5Cursor", "N5Bank", "N5Partial"})

    def test_decode_every_word(self):
        for addr in range(16384):
            mask = select(addr)
            samples = list(captured("bank", ["1", f"{addr:x}", "0", f"{mask:x}"] + ["0"]*4))
            self.assertEqual(samples[0], ((1, addr, addr // 512), (1 - addr % 2, addr % 2)))
            self.assertEqual(samples[1][1], (0, 0))

    def test_capture_skips_inactive(self):
        self.assertFalse(list(captured("sum", ["0"]*10)))
        self.assertFalse(list(captured("dot", ["0"]*10)))
        self.assertEqual(list(captured("mask", ["7", "7f", "0"])), [([7], [127])])

    def test_local_cases_fit(self):
        counts = Counter(EXPECTED)
        for key, pins, outputs in directed():
            counts[key] += 1
            for values, ports in zip((pins, outputs), INTERFACE[key], strict=True):
                for value, width in zip(values, ports.values(), strict=True):
                    self.assertLess(value, 1 << width)
                    self.assertGreaterEqual(value, 0)
        units = archive("units")["units"]
        for key, top in MODULES.items():
            result = units[top]
            self.assertEqual(result["samples_per_engine"], counts[key])
            self.assertEqual(set(result["hardware"]), {"v", "sv", "rtlil", "gates"})
            self.assertLessEqual(1, result["fault"]["sample"])
            self.assertLessEqual(result["fault"]["sample"], counts[key])
            self.assertEqual(result["fault"]["tick"] is None, key not in EXPECTED)
            source = (FIXTURE/"examples/n5"/(top+".xdl")).read_text()
            self.assertNotEqual(one(source, *FAULTS[key]), source)

    def test_runtime_scope(self):
        records = archive("inputs")
        original = bytes(1+i%223 for i in range(FEATURE_SIZE))
        for case, channels in (("layout", range(16)), ("tail", [54]), ("padding", [55])):
            changed = mutate(original, case)
            impacted = {i for i, (x, y) in enumerate(zip(changed, original, strict=True)) if x != y}
            allowed = {feature_offset(y, x, c) for y in range(33) for x in range(24) for c in channels}
            self.assertEqual(impacted, allowed)
            entry = records[case]
            self.assertEqual(entry["original_crc_accepted"], case == "padding")
            changes = entry["first_changed_tick"]
            order = ["R", "bank"] if case == "padding" else ["R", "bank", "dot", "sum", "Q"]
            self.assertEqual(set(changes), set(order))
            self.assertEqual(sorted(changes.values()), [changes[key] for key in order])

    def test_ambiguous_anchor_fails(self):
        for count in [0, 2]:
            with self.assertRaises(ValueError):
                one("abc"*count, "abc", "other")


if __name__ == "__main__":
    unittest.main()
