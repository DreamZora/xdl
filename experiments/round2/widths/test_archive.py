"""Check the evidence against the patch, source matrix and independent vectors."""
import json
from pathlib import Path
import unittest

from ...conv.quant import __main__ as quant
from ...stage7d.measure import digest
from ...stage8b.simulation.trace import stimuli
from ...stage8b.storage.oracle import Case
from .build import PATCH
from .front import CASES, probe
from .hardware import VARIANTS, checksum, ram_source, ram_vectors
from .measure import DECL, source


def read(name):
    return json.loads(Path(__file__).with_name(name).read_text())


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = read("results.json")

    def test_diagnostics(self):
        self.assertEqual(self.report["sha256"]["patch"], digest(PATCH))
        self.assertFalse(self.report["quick"])
        self.assertEqual(len(self.report["diagnostics"]), len(CASES))
        for name, binding, code, token in CASES:
            entry = self.report["diagnostics"][name]
            self.assertEqual(binding, entry["binding"])
            if not code:
                self.assertEqual(entry["candidate"], "uint[8]")
            else:
                self.assertEqual(entry["candidate"]["code"], code)
                self.assertEqual(entry["candidate"]["token"], token)
            for d in (entry["candidate"], entry["original"]):
                if isinstance(d, dict):
                    line = probe(binding).splitlines()[d["line"]-1]
                    self.assertEqual(d["token"], line[d["column"]-1:d["end_column"]-1])

    def test_writes_and_unknowns(self):
        data = self.report["memory"]
        self.assertEqual((data["frozen_suffix"]["code"], data["frozen_suffix"]["token"]),
                         ("E_TYPE", "chosen"))
        self.assertEqual(len(data["cases"]), 12)
        for key, item in data["cases"].items():
            w, high, primed, variant = key.split("/")
            case = Case("read_old", int(w), 3)
            rows = ram_vectors(case, int(high), int(primed))
            self.assertEqual(item["source"], checksum(ram_source(case, variant, int(high))))
            self.assertEqual(item["vectors"], checksum(stimuli(rows)))
            self.assertEqual(item["trace"], data["cases"][key.rsplit("/", 1)[0]+"/current"]["trace"])
            self.assertEqual(item["orc"], "E_TARGET")
            self.assertEqual(set(item["hardware"]), set(quant.TARGETS))
            for path in item["hardware"].values():
                self.assertEqual(path["mapped"]["flops"], 36 if high == "384" else 32)
                if (w, high, primed) == ("9", "128", "0"):
                    self.assertEqual(path["unwritten_differences"], [
                        ["mapped.v", n, p, "xxxxxxxxx", "0xxxxxxxx"]
                        for n, p in ((2, "after"), (3, "before"), (3, "after"), (4, "before"))])
                else:
                    self.assertNotIn("unwritten_differences", path)

    def test_quant(self):
        for mode in VARIANTS:
            item = self.report["quant"][mode]
            self.assertEqual(item["samples"], len(list(quant.inputs())))
            self.assertEqual(item["spec"], digest(quant.SPEC))
            self.assertEqual(item["source"], checksum(source("baseline" if mode == "current" else mode, 128)))
            self.assertEqual(item["nodes"], 84 if mode == "current" else 82)
            for target in quant.TARGETS:
                self.assertEqual(item["hardware"][target]["mapped"], 422 if target == "gates" else 720)

    def test_cost(self):
        cost = read("cost.json")
        for k, ref in (("baseline", "original"), ("candidate", "candidate")):
            self.assertEqual(cost["sha256"][k], self.report["sha256"][ref])
        self.assertEqual(cost["responses"]["baseline"], cost["responses"]["unchanged"])
        for mode in DECL:
            self.assertEqual(cost["sources"][mode], [checksum(source(mode, b)) for b in (128, 384)])
            for lifetime in ("cold", "warm"):
                times = cost["ns"][mode][lifetime]
                self.assertEqual(len(times), 101)
                self.assertTrue(all(t > 0 for t in times))
