"""Rebuild and verify both full reports from the immutable first run and small delta."""
from copy import deepcopy
import json
import unittest

from ..stage33b.__main__ import digest
from . import HERE
from .grade import digest as text_digest
from .recheck import compare_answers, compare_topology, gate


def checksum(value):
    return text_digest(json.dumps(value, sort_keys=True, indent=2)+"\n")


class Recheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patch = json.loads((HERE/"recheck.json").read_bytes())
        cls.data = json.loads((HERE/"results.json").read_bytes())
        cls.topology = json.loads((HERE/"control.json").read_bytes())
        cls.data["compilers"]["candidate"] = cls.patch["candidate"]
        for task, cases in cls.patch["mappings"].items():
            for name, new in cases.items():
                gate(cls.data, task, name).update(new["hardware"])
                cls.topology[task][name]["gates"] = new["topology"]

    def test_full_reports(self):
        self.assertEqual(self.patch["candidate"][:8], "363ed866")
        self.assertEqual(self.patch["originals"],
                         {f: digest(HERE/f) for f in ("results.json", "control.json")})
        self.assertEqual(checksum(self.data), self.patch["results"])
        self.assertEqual(checksum(self.topology), self.patch["control"])
        compare_answers(self.data)
        self.assertEqual(compare_topology(self.data, self.topology), self.patch["mappings"])

    def test_observations_and_other_outputs_must_match(self):
        for form, field in (("gates", "trace"), ("gates", "ff"), ("sv", "source")):
            bad = deepcopy(self.data)
            bad["answers"]["a-native"]["first"]["cases"]["8x8"]["hardware"][form][field] = 0
            with self.assertRaises(ValueError):
                compare_answers(bad)
        for group in ("b-native", "b-library"):
            bad = deepcopy(self.topology)
            bad[group]["5x4"]["gates"]["control"]["ff"] += 1
            with self.assertRaises(ValueError):
                compare_topology(self.data, bad)

    def test_native_changes(self):
        original = json.loads((HERE/"results.json").read_bytes())
        original_depth = json.loads((HERE/"control.json").read_bytes())
        changes = []
        for task, cases in self.patch["mappings"].items():
            for width, updated in cases.items():
                prev = original_depth[task][width]["gates"]
                for variant, row in updated["topology"].items():
                    old = prev[variant]
                    prior = gate(original, task, width) if variant == "first" else old
                    after = updated["hardware"] if variant == "first" else row
                    changes.append((row["depth"]-old["depth"],
                                    after["combinational"]-prior["combinational"],
                                    after["source"] != prior["source"],
                                    after["mapped"] != prior["mapped"]))
        self.assertEqual(len(changes), 18)
        self.assertEqual(sum(d < 0 for d, *_ in changes), 11)
        self.assertEqual(max(d for d, *_ in changes), 0)
        self.assertEqual(sorted(n for _, n, *_ in changes if n), [4, 4, 11, 11])
        self.assertEqual(sum(x for _, _, x, _ in changes), 15)
        self.assertTrue(all(x == y for _, _, x, y in changes))
