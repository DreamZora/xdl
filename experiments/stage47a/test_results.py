"""Recompute all vectors, observed pins and origins from the committed sources."""
from hashlib import sha256
import json
import unittest

from xumi_tools.expand import expand
from ..stage39c.hardware import expected
from ..stage39c.project import encoded
from .oracle import CONFIGS, trace
from .project import HERE, FORMATS


def digest(text):
    return sha256(text.encode()).hexdigest()


class CallerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((HERE/"results.json").read_text())

    def test_designs(self):
        keys = set()
        total = 0
        for top, configs in CONFIGS.items():
            for i in [-1, *range(len(configs))]:
                hand = i < 0
                params = configs[max(i, 0)]
                key = top+("Hand" if hand else str(i))
                keys.add(key)
                info = self.record["cases"][key]
                self.assertEqual(info["params"], params)
                if hand:
                    text = (HERE/(top+".xum")).read_text()
                else:
                    result = expand(HERE/(top+".xum.in"), params, root=HERE)
                    text = result.text
                    self.assertEqual(digest(result.sidecar(top+".xum")), info["sidecar"])
                    self.assertGreater(info["coordinates"], 0)
                    total += info["samples"]
                d, rows, counts, state = trace(top, params)
                self.assertEqual(digest(text), info["source"])
                self.assertEqual(digest(encoded(rows)), info["vectors"])
                self.assertEqual((len(rows), counts, state), (info["samples"], info["counts"], info["state"]))
                self.assertEqual(set(info["hardware"]), set(FORMATS))
                observed = digest("\n".join(expected(d, rows))+"\n")
                for fmt, output in info["hardware"].items():
                    self.assertEqual(output["trace"], observed)
                    self.assertEqual(output["cells"]["SB_DFFESR"], state)
                    if hand:
                        self.assertEqual(output["cells"], self.record["cases"][top+"0"]["hardware"][fmt]["cells"])
        self.assertEqual(set(self.record["cases"]), keys)
        self.assertEqual(total, 5917)

    def test_origins(self):
        self.assertEqual(self.record["loop"]["diagnostic"], "E_COMB_LOOP")
        self.assertEqual(self.record["loop"]["sites"], [[9, 0, 2], [12, 1, 3], [12, 2, 4]])
        for top, coord, sample in (("Deskew", [1], 4), ("Morph", [0, 1], 5)):
            fault = self.record["cases"][top+"0"]["fault"]
            self.assertEqual(fault["site"]["coordinate"], coord)
            self.assertIn(f"sample {sample} phase=after", fault["first"])
            self.assertNotEqual(fault["site"]["line"], fault["detected"]["line"])

    def test_counts(self):
        cases = self.record["cases"]
        self.assertEqual(cases["Deskew1"]["definitions"], 2)
        self.assertEqual(cases["Deskew1"]["instances"], 4)
        for i, params in enumerate(CONFIGS["Morph"]):
            self.assertEqual(cases[f"Morph{i}"]["counts"]["accepted"], 1 << (params["ROWS"]*params["COLS"]))
        for i in range(3):
            c = cases[f"Deskew{i}"]["counts"]
            self.assertGreater(c["held"], 0)
            self.assertEqual(c["delivered"]+c["flushed"], c["accepted"])
