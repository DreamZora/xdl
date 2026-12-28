"""Check generated-register metadata and the lossless SDF name conversion."""
import json
import unittest

from .device import FORMS, HERE, digest, normalize_sdf


class GeneratedDevice(unittest.TestCase):
    def test_sdf_names(self):
        cells = {name: dict(connections=dict(O=[1], I=[2])) for name in ("tap$0", "out[2]")}
        text = (r"(INSTANCE tap\$0) (INSTANCE out\[2\]) "
                r"(INTERCONNECT tap\$0/O out\[2\]/I (5:5:5) (5:5:5))")
        self.assertEqual(normalize_sdf(text, cells), text.replace("\\", ""))
        for changed in (text.replace(r"\$0", "$0"), text.replace("tap", "gap"),
                        text + r" (INSTANCE tap\$0)", text.replace("/I ", "/W "),
                        text.replace(r"\[2\]/I", r"\[9\]/I")):
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "SDF"):
                normalize_sdf(changed, cells)

    def test_product_evidence(self):
        data = json.loads((HERE / "device.json").read_bytes())
        prior = json.loads((HERE.parent / "stage59external/results.json").read_bytes())
        self.assertEqual(data["sources"], [digest(f) for f in FORMS["generated"]])
        self.assertEqual(data["package"], prior["package"])
        self.assertEqual(data["tools"]["model"], prior["model"])
        self.assertEqual([(r["mode"], r["stages"]) for r in data["cases"]], [(1, 2), (1, 3), (2, 2), (2, 3)])
        for row in data["cases"]:
            mode, n = row["mode"], row["stages"]
            self.assertEqual(row["scopes"], [f"delay$gen${i}" for i in range(n)])
            for form in ("explicit", "packed"):
                device = prior["cases"][f"{form}-{mode}-{n}"]["device"]
                self.assertEqual(row["template"], device["mode"])
                for phase in ("mapped", "routed"):
                    self.assertEqual(row[phase]["cells"], device[phase]["cells"])
                    self.assertEqual(row[phase]["observations"], 196702)
                timing = row["timing"]
                for k in ("arrivals", "product_paths", "fabric_paths", "data_setup"):
                    self.assertEqual(timing[k], device["timing"][k])
                self.assertEqual(timing["ceil_ps"] + timing["slack_ps"], 20000)
                self.assertGreater(timing["slack_ps"], 0)
