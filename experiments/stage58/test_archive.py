"""Rebuild input identities, enumerate old states and check the archived fault predictions."""
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import unittest

from ..stage54bind.trials import digest
from . import CASES, DEPTH, EXAMPLE, FAULTS, HERE, logical, predict, stimulus
from .fixtures import mutate


class Acceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE / "results.json").read_bytes())["results"]

    def test_each_state_and_transition_once(self):
        for top, depth in DEPTH.items():
            tagged = top == "Tagged"
            rows = list(stimulus(top))
            expected = list(predict(top, rows))
            self.assertEqual(expected[:4], [None, 2, 2, 2])
            state = (2,) * depth
            observed = []
            for pos in range(4, len(rows), 4):
                v, sample, changed, back = rows[pos:pos + 4]
                self.assertEqual([row["clk"] for row in (v, sample, changed, back)],
                                 [0, 1, 1, 0] if tagged else [1, 0, 0, 1])
                self.assertEqual(v, dict(sample, clk=v["clk"]))
                self.assertEqual(back, dict(changed, clk=v["clk"]))
                self.assertTrue(all(sample[k] != changed[k] for k in sample if k != "clk"))
                data = v["d"] + v.get("tag", 0) * 2
                ce = v.get("ce", 1)
                if ((pos - 4) // 4) % (2 * depth) == depth:
                    observed.append((*state, v["rst"], ce, data))
                before = state[0]
                if v["rst"] == int(tagged):
                    state = (2,) * depth
                elif ce:
                    state = state[1:] + (data,)
                self.assertEqual(expected[pos:pos + 4], [before] + [state[0]] * 3)
            self.assertEqual(len(observed), CASES[top])
            self.assertCountEqual(observed, product(*[range(4)] * depth, range(2),
                                                    range(2) if tagged else [1], range(4)))

    def test_files_and_outputs(self):
        self.assertEqual(set(self.report), set(DEPTH))
        for top, cases in self.report.items():
            self.assertEqual(set(cases), {"original", *FAULTS[top]})
            rows = list(stimulus(top))
            truth = list(predict(top, rows))
            trace = "".join(json.dumps(dict(inputs=r, expect=logical(top, w))) + "\n"
                            for r, w in zip(rows, truth, strict=True))
            for name, case in cases.items():
                fault = "" if name == "original" else name
                with TemporaryDirectory() as tmp:
                    local = copytree(EXAMPLE / "local", Path(tmp) / "local")
                    mutate(local, top, fault)
                    self.assertEqual(case["package"], {p.name: digest(p) for p in local.iterdir() if p.is_file()})
                self.assertEqual(case["source"], digest(EXAMPLE / (top + ".xdl")))
                self.assertEqual(case["events"], len(rows))
                self.assertEqual(case["trace"], sha256(trace.encode()).hexdigest())
                bad = [i for i, (x, y) in enumerate(zip(truth, predict(top, rows, fault), strict=True), 1)
                       if x != y]
                self.assertEqual(bool(bad), fault not in ("", "rerouted"))
                self.assertEqual(case["first"], bad[:1])
                self.assertEqual(case["mismatches"], len(bad))
                self.assertEqual(case["leaf"], "E_SIM" if bad else dict(status="passed", cases=CASES[top]))
                self.assertIs(case["stale_rejected"], bool(fault))
                if fault:
                    self.assertEqual(case["wiring"], dict(rejected=True))
                else:
                    self.assertEqual(case["wiring"]["cell"], "Lab" + top)
                    self.assertEqual([len(chain) for chain in case["wiring"]["chains"].values()],
                                     [DEPTH[top]] * 2)
                    self.assertEqual(case["wiring"]["pins"]["CLR"], "rst" if top == "Tagged" else "!rst")
