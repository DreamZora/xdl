from hashlib import sha256
import json
from pathlib import Path
import unittest

from ...stage5.runner import edit
from . import oracle


class StorageTests(unittest.TestCase):
    def test_all_addresses_and_holds(self):
        for case in oracle.CASES[:2]:
            rows = list(oracle.memory(case))
            self.assertTrue(all(row["inputs"]["rst"] == 0 for row in rows))
            collisions = {p["ra"] for row in rows if (p := row["inputs"])["re"] and p["we"]
                          and p["ra"] == p["wa"]}
            self.assertEqual(collisions, set(range(case.depth)))
            self.assertEqual([r["after"]["dout"]["value"] for r in rows[2:4]],
                             list(oracle.patterns(case.width)))
            self.assertEqual(rows[3]["after"], rows[4]["after"])
            self.assertEqual(rows[5]["after"]["dout"]["known"], 0)
            self.assertEqual(rows[6]["after"]["dout"]["known"], (1 << case.width) - 1)

    def test_async_before_edge_and_saved_group(self):
        rows = list(oracle.cursor())
        self.assertEqual([r["after"]["address"]["value"] for r in rows[:13]],
                         [2048, 2558, 2558, 2558, 2558, 2559, 2048, 2558,
                          2559, 2559, 2048, 2559, 2048])
        self.assertEqual(rows[12]["before"]["address"]["value"], 2048)
        self.assertEqual(rows[12]["before"]["fetch"]["value"], 1)
        self.assertEqual(rows[15]["after"]["address"]["value"], 11 * 512)
        self.assertEqual(rows[-2]["after"]["address"]["value"], 14 * 512 - 1)

    def test_report(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertFalse(report["quick"])
        names = set()
        for case in oracle.CASES:
            rows = list(oracle.memory(case) if case.width else oracle.cursor())
            for label, mutation in {"normal": None, **oracle.mutations(case)}.items():
                name = case.top + "/" + label
                names.add(name)
                item = report["designs"][name]
                src = case.source
                self.assertEqual(item["vectors"], sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest())
                if mutation:
                    old, new, (i, phase, pin, want, got) = mutation
                    src = edit(src, old, new)
                    self.assertEqual(rows[i-1][phase][pin]["value"], want)
                    first = item["first_difference"]
                    self.assertEqual(first[:3], [i, phase, pin])
                    self.assertEqual([int(x, 2) for x in first[3:]], [want, got])
                else:
                    self.assertIsNone(item["first_difference"])
                    self.assertEqual(set(item["implicit_rejections"]), {"interpreter", "orc"})
                self.assertEqual(item["source"], sha256(src.encode()).hexdigest())
                self.assertEqual(set(item["hardware"]), {"v", "sv", "rtlil", "gates"})
                for hw in item["hardware"].values():
                    if case.width:
                        self.assertEqual(hw["mapped_pack"]["primitives"], hw["mapped"]["cells"])
                        self.assertEqual(hw["mapped_pack"]["initialized_bits"], 0)
        self.assertEqual(names, set(report["designs"]))
