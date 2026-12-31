"""Offline audit of the paired migration receipt and both dependency sets."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest

from xumi_tools.project import digest
from ...evidence import read_json
from ...holdout import RECORDED
from ...stage76 import fingerprint, lines
from ...stage80select.checked import source
from . import (BROKEN, CASES, DUAL, HERE, LIBRARY, PRIVATE, ROOT, SELECT, component,
               expected, lock_value, vectors)


class Migration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"results.json").read_bytes())
        cls.rows = cls.data["cases"]
        cls.std, cls.dual = [json.loads((HERE/(name+"-lock.json")).read_bytes())
                             for name in ("rc1", "dual")]

    def test_identities_and_locks(self):
        self.assertEqual(digest(HERE/"results.json"), "08e6d02be5e380b558bb54662a5c22f17701ce50ce30c64a82850b36bec3148a")
        saved = read_json(RECORDED, "experiments/stage83mig/results.json")["identity"]["kits"]
        self.assertEqual(self.data["kits"], {k: saved[k] for k in ("rc1", "rc2")})
        self.assertEqual(self.std, lock_value(ROOT, False))
        self.assertEqual(self.dual["library_roots"], ["extra", "stdlib"])
        files = self.dual["imports"]
        self.assertEqual(len(files), len(self.std["imports"])+4)
        for path, item in self.std["imports"].items():
            self.assertEqual(files[path], item)
        for path in (LIBRARY/"checked").glob("*.xdl"):
            name = "extra/checked/"+path.name
            self.assertEqual(files[name]["key"], "checked.select")
            self.assertEqual(files[name]["public"], name != PRIVATE)
            self.assertEqual(files[name]["sha256"], digest(DUAL if name == PRIVATE else path))

    def test_vectors_and_artifacts(self):
        self.assertEqual(set(self.rows), {case.key for case in CASES})
        total = differences = 0
        for case in CASES:
            row = self.rows[case.key]
            self.assertEqual(row["states"], dict(rc1="rebuilt", compiler="rebuilt", stdlib="reused",
                                                 migrate="rebuilt", fresh="reused", revert="reused",
                                                 rc1_again="reused"))
            modes = {"rc1": "std", "dual": "dual"}
            if case.n == 3:
                modes["broken"] = "broken"
            self.assertEqual(len({row[name]["key"] for name in modes} | {row["rc2_key"]}), len(modes)+1)
            stimuli = lines(dict(inputs=pins) for pins, _ in vectors(case))
            for name, mode in modes.items():
                record = row[name]
                lock = deepcopy(self.std if mode == "std" else self.dual)
                if mode == "broken":
                    lock["imports"][PRIVATE]["sha256"] = sha256(BROKEN).hexdigest()
                self.assertEqual(record["lock"], fingerprint(lock))
                text = source(SELECT/("Cold"+case.name+".xdl"), mode != "std")
                self.assertEqual(record["top"], sha256(text.encode()).hexdigest())
                self.assertEqual(record["inputs"], sha256(stimuli.encode()).hexdigest())
                self.assertEqual(record["legal"], row["rc1"]["legal"])
                self.assertEqual(set(record["artifacts"]), {"signature", "ir", "sv", "v", "timing"})
                self.assertEqual(record["artifacts"]["signature"], row["rc1"]["artifacts"]["signature"])
                trace = list(expected(case, mode))
                self.assertEqual(record["events"], len(trace))
                self.assertEqual(record["trace"], fingerprint(trace))
                for obs, bit in zip(trace, record["valid"], strict=True):
                    self.assertEqual(obs["after"]["valid"], dict(known=int(bit != "x"), value=int(bit == "1")))
            total += row["dual"]["events"]
            for old, new in zip(row["rc1"]["valid"], row["dual"]["valid"], strict=True):
                if old != new:
                    self.assertEqual((old, new), ("x", "1"))
                    differences += 1
            if case.n == 3:
                self.assertEqual(row["dual"]["valid"], "11110x1xx")
                self.assertEqual(row["broken"]["valid"], "1"*9)
        self.assertEqual((total, differences), (48, 20))

    def test_refusals(self):
        count = 0
        for case in CASES:
            changes = dict.fromkeys(("upgrade", "downgrade"), ["imports", PRIVATE])
            if case.n == 3:
                unused = "XOneHotDecode" if case.w else "XMux"
                for key, path in dict(declaration="extra/checked/select.xdl",
                                      active=f"extra/checked/{component(case)}.xdl",
                                      unused=f"extra/checked/{unused}.xdl",
                                      transitive=f"stdlib/std/{component(case)}.xdl",
                                      equivalent=PRIVATE, broken=PRIVATE, reverse=PRIVATE).items():
                    changes[key] = ["imports", path, "sha256"]
            errors = self.rows[case.key]["refusals"]
            self.assertEqual(errors.keys(), changes.keys())
            for key, path in changes.items():
                modes = ("locked-hot", "locked-cold", "default-hot", "default-cold")
                self.assertEqual(errors[key], dict(changed=path, modes=dict.fromkeys(modes, "E_LOCK")))
                count += len(modes)
        self.assertEqual(count, 104)
