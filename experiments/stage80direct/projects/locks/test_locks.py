"""Recompute the actual test vectors, lock delta and all recorded traces."""
from hashlib import sha256
import json
from pathlib import Path
from xumi_tools.project import digest, encoded
from ....stage76 import fingerprint
from tempfile import TemporaryDirectory
import unittest

from ....stage78lang.replay import fingerprint as library_hash
from ... import ORIGINAL, prepare_snapshot
from .. import ARMS, second_input
from . import HERE, PRIVATE, expected_lock, project
from ....stage80second import cases


class Locks(unittest.TestCase):
    def test_inputs(self):
        data = json.loads((HERE/"results.json").read_bytes())
        reference = json.loads(second_input("results.json"))
        self.assertEqual(data["compiler"], reference["identity"]["compiler"])
        with TemporaryDirectory() as folder:
            library = Path(folder)/"lib"
            self.assertEqual(data["library"], library_hash(prepare_snapshot(ORIGINAL, library)))
            self.assertEqual(encoded(data["lock"]), expected_lock(library))
        self.assertEqual(len(data["projects"]), 6)
        for case, _ in cases():
            old = reference["projects"][case.name]
            rows = [dict(sample=i, after=row[1], before=row[2] if len(row) > 2 and i > 1 else None)
                    for i, row in enumerate(case.vectors, 1)]
            rows.append(dict(engine="interpreter", status="ok", checked=len(rows), samples=len(rows)))
            for arm in ARMS:
                group = data["projects"][case.name+"/"+arm]
                with TemporaryDirectory() as folder:
                    self.assertEqual(group["files"], project(Path(folder), case, arm))
                self.assertEqual(group["files"]["vectors.jsonl"], old["vectors"])
                self.assertEqual(group["files"][case.name+".xdl"], old["arms"][arm]["baseline"]["source"])
                for key in ("rc2", "direct"):
                    self.assertEqual(group[key]["trace"], dict(rows[-1], sha256=fingerprint(rows)))

    def test_locks(self):
        data = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(digest(HERE/"results.json"), "24e3fb5544294aac52dc985842eed6c6943fcb66917a5fc80dbf1765dd48a9e9")
        original_lock = sha256(second_input("locks/rc1-lock.json")).hexdigest()
        for group in data["projects"].values():
            old, new = group["rc2"], group["direct"]
            self.assertEqual(old["lock"], original_lock)
            self.assertEqual(new["lock"], fingerprint(data["lock"]))
            self.assertNotEqual(old["key"], new["key"])
            self.assertNotEqual(old["artifacts"]["ir"], new["artifacts"]["ir"])
            self.assertEqual(old["artifacts"]["signature"], new["artifacts"]["signature"])
            for key in ("upgrade", "private", "downgrade"):
                field = ["imports", PRIVATE]+(["sha256"] if key == "private" else [])
                modes = ("locked-hot", "locked-cold", "default-hot", "default-cold")
                self.assertEqual(group["refusals"][key], dict(changed=field, modes=dict.fromkeys(modes, "E_LOCK")))
