"""Keep an executable ownership check for every exporter of the trial pair."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xdl_tools.project import digest
from ...stage86edits import RC2
from .. import prepare, prepare_snapshot
from . import HERE, LIBS, vectors


class Catalog(unittest.TestCase):
    def test_both_owners(self):
        data = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(data["compiler"], RC2)
        self.assertEqual(data["source"], digest(HERE/"Duo.xdl"))
        with TemporaryDirectory() as tmp:
            before, after = Path(tmp)/"before", Path(tmp)/"after"
            old = prepare_snapshot(HERE.parents[2]/"stdlib", before)
            new = prepare(HERE.parents[2]/"stdlib", after)
            self.assertEqual(new, {**old, "native/coding.xdl": data["after"]})
            self.assertNotEqual(data["before"], data["after"])
            self.assertEqual(old["native/coding.xdl"], data["before"])
            owners = set()
            for file in after.rglob("*.xdl"):
                text = file.read_text()
                if "export XMux " in text or "export XOneHotDecode " in text:
                    owners.add(str(file.relative_to(after)))
                    private = [line for line in text.splitlines() if "private XIndexValid " in line]
                    self.assertEqual(len(private), 1)
                    self.assertEqual((file.parent/private[0].split('"')[1]).resolve(), after/"std/XIndexValid.xdl")
            self.assertEqual(owners, {f"{k}/coding.xdl" for k in LIBS})
            with self.assertRaises(FileExistsError):
                prepare(HERE.parents[2]/"stdlib", after)

    def test_lock_and_traces(self):
        results = json.loads((HERE/"results.json").read_bytes())["results"]
        self.assertEqual(set(results), set(LIBS))
        self.assertIn("E_MODULE", results["native"]["prior"])
        self.assertEqual(results["std"]["prior"], "same IR")
        self.assertEqual(results["native"]["trace"], results["std"]["trace"])
        self.assertNotEqual(results["native"]["lock"], results["std"]["lock"])
        rows = list(vectors())
        self.assertEqual(len(rows), 256)
        self.assertEqual(sum(x["expect"]["selected"] for x in rows), 192)
        for key, item in results.items():
            self.assertEqual(item["private"]["key"], key+".coding")
            self.assertFalse(item["private"]["public"])
            self.assertEqual(item["private"]["sha256"], digest(HERE.parent/"XIndexValid.xdl"))
            self.assertEqual(item["trace"]["checked"], len(rows))
            self.assertIn(key+"$coding$$XIndexValid$N$3", item["units"])
            self.assertIn("E_LIBRARY", item["conflict"])
            self.assertEqual(item["stale"]["modes"],
                             {k+"-"+m: "E_LOCK" for k in ("locked", "default") for m in ("hot", "cold")})
