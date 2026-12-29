"""Check frozen source identities, per-bit behavior and reported costs offline."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage78lang.replay import digest, fingerprint
from ...stage80fourth.__main__ import fault_message
from ...stage80fourth.test_fourth import split
from ...stage80select import HERE as ROUND1, unpack
from .. import ORIGINAL, prepare_snapshot
from . import HERE, ORDER, STAGES


class DirectEdits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())
        cls.cases = cls.report["cases"]

    def test_source_and_kit(self):
        with TemporaryDirectory() as tmp:
            library = prepare_snapshot(ORIGINAL, Path(tmp)/"trial")
        self.assertEqual(self.report["candidate"], fingerprint(library))
        self.assertEqual(self.report["task"], digest(HERE/"TASK.md"))
        kit = json.loads((ROUND1/"results.json").read_bytes())
        for field in ("identity", "tools"):
            self.assertEqual(self.report[field], kit[field])
        self.assertEqual(set(self.cases), {f"{stage}/{name}/{style}" for stage in STAGES for name, style in ORDER})
        for key, row in self.cases.items():
            stage, name, style = key.split("/")
            self.assertEqual(row["source"], digest(HERE/stage/style/(name+".xdl")))

    def test_replay(self):
        for stage, cases in STAGES.items():
            for case in cases:
                rows = [(b, case.expect(b)) for b in case.inputs_text()]
                trace = fingerprint([split(case, want) for _, want in rows])
                known = [dict(inputs=unpack(case.inputs, b), expect=unpack(case.outputs, want))
                         for b, want in rows if "x" not in b]
                result = fingerprint([dict(sample=i, before=None, after=r["expect"])
                                      for i, r in enumerate(known, 1)])
                for style in ("explicit", "library"):
                    row = self.cases[f"{stage}/{case.name}/{style}"]
                    self.assertEqual((row["rows"], row["known"]), (len(rows), len(known)))
                    self.assertEqual(row["invalid"], sum(not r["expect"]["valid"] for r in known))
                    self.assertEqual((row["vectors"], row["events"]), (fingerprint(rows), trace))
                    expected = dict(trace=result)
                    if stage == "first":
                        source = HERE/stage/style/(case.name+".xdl")
                        expected.update(injected=fault_message(case, source, known), restored=len(known))
                    for engine in ("interpreter", "orc"):
                        self.assertEqual(row[engine], expected)
                    for hw in row["hardware"].values():
                        for phase in ("pre", "post"):
                            self.assertEqual(hw[phase], dict(trace=trace, lost={}))

    def test_costs(self):
        for key, (words, gates, depth) in {
            "start/Select/explicit": (20, 20, 3), "start/Select/library": (23, 23, 3),
            "first/Select/explicit": (23, 23, 2), "first/Select/library": (23, 23, 2),
            "start/Decode/explicit": (24, 24, 4), "start/Decode/library": (15, 14, 3),
            "first/Decode/explicit": (21, 20, 4), "first/Decode/library": (13, 13, 3),
        }.items():
            row = self.cases[key]
            self.assertEqual(set(row["hardware"]), {"sv", "v", "rtlil", "gates"})
            self.assertEqual(sum(row["gates"].values()), gates)
            for fmt, hw in row["hardware"].items():
                count = gates if fmt == "gates" else words
                self.assertEqual(hw["cost"], dict(combinational=count, depth=depth, flops=0))
