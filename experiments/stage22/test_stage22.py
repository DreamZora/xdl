"""Offline checks for contracts, observer failures and the recorded replay."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.observe import Difference

from ..stage6a.oracle import vectors_text
from ..stage6b import runner as events
from ..stage13.cases import event_case, signed
from .__main__ import inventory
from .cases import grant, pick, plans, quantize, stored
from .project import graph, prepare
from .runner import watch


class Contracts(unittest.TestCase):
    def test_lowest_set(self):
        for pins, out in pick(1).vectors:
            value = pins["replacement"] if pins["mask"] else pins["prior"]
            self.assertEqual(out, dict(selected=value, valid=value, multiple=0,
                                       changed=int(value != pins["prior"])))
        values = [out for _, out in pick(3).vectors]
        self.assertEqual(len(values), 516)
        self.assertEqual(values[0], dict(selected=1, valid=1, multiple=1, changed=1))

    def test_ties_and_clip(self):
        values = [out for _, out in quantize(10, 3, 5).vectors]
        self.assertEqual([signed(row["rounded"], 8) for row in values[:6]], [0, 0, 2, -2, 64, -64])
        self.assertEqual([signed(row["residue"], 8) for row in values[:6]], [0, 0, 0, 0, 49, -48])
        self.assertEqual([row["inexact"] for row in values[:6]], [1, 1, 1, 1, 1, 0])
        for row in values:
            self.assertEqual(signed(row["rounded"], 8),
                             signed(row["data_out"], 5) + signed(row["residue"], 8))
            self.assertEqual(row["clipped"], int(bool(row["residue"])))

    def test_ready(self):
        a = grant(8).vectors
        _, after, before = a[3]
        self.assertEqual((before["ready_in"], after["ready_in"]), (0, 1))
        self.assertEqual((before["source_b"], after["source_b"]), (0, 1))
        self.assertEqual((a[8][0]["rst"], a[8][2]["valid_out"], a[8][1]["valid_out"]), (1, 1, 0))
        b = stored(8, 3).vectors
        self.assertEqual((b[1][1]["staged"], b[1][1]["valid_out"]), (1, 0))
        self.assertEqual(b[2][1]["data_out"], b[1][0]["data_in"])
        self.assertEqual((b[4][1]["staged"], b[4][1]["fifo_used"], b[4][1]["ready_in"]), (1, 3, 0))
        _, after, before = b[9]
        self.assertEqual((before["ready_in"], before["fifo_used"], after["fifo_used"]), (1, 3, 3))

    def test_hold(self):
        case = grant(8)
        stream = [dict(before=pre, after=post.copy()) for _, post, pre in case.vectors]
        self.assertGreater(watch(case, map(json.dumps, stream))["cancelled_holds"], 0)
        stream[2]["after"]["source_b"] = 1
        with self.assertRaises(Difference) as error:
            watch(case, map(json.dumps, stream))
        self.assertEqual(error.exception.key, (3, "after", "source_b", 0, 1))
        self.assertEqual(error.exception.rule, "hold")


class Archive(unittest.TestCase):
    snapshot = Path(__file__).with_name("results.json")
    rc1 = True

    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(cls.snapshot.read_text())
        cls.rows = cls.report["cases"]

    def test_inputs(self):
        self.assertFalse(self.report["quick"])
        self.assertEqual(self.report["files"], inventory(self.rc1))
        self.assertEqual(set(self.rows), {f"{c.key}/{v}" for c, v in plans()})
        for case, variant in plans():
            key = f"{case.key}/{variant}"
            with self.subTest(key=key), TemporaryDirectory() as tmp:
                _, sources, fault = prepare(Path(tmp), None, case, variant, rc1=self.rc1)
                row = self.rows[key]
                self.assertEqual(row["sources"], sources)
                self.assertEqual(row["first_difference"], list(fault) if fault else None)
                data = events.vectors(event_case(case), True) if case.name == "LevelMonitor" else vectors_text(case)
                self.assertEqual(row["vectors"], sha256(data.encode()).hexdigest())
                self.assertEqual(row["samples"], len(case.vectors))
                self.assertEqual(row["samples"], self.rows[f"{case.key}/group"]["samples"])
                self.assertEqual(row["vectors"], self.rows[f"{case.key}/group"]["vectors"])
                self.assertEqual(set(row["paths"].values()), set(graph(case, variant)))

    def test_coverage(self):
        counts = Counter()
        for case, variant in plans():
            row = self.rows[f"{case.key}/{variant}"]
            engines = row["engines"]
            expected = "detected" if variant == "fault" else "passed"
            self.assertEqual(engines["interpreter"]["status"], expected)
            orc = "E_TARGET" if case.name in ("StoredFifo", "LevelMonitor") else expected
            self.assertEqual(engines["orc"]["status"], orc)
            counts[orc] += 1
            if orc != "E_TARGET":
                self.assertEqual(engines["orc"], engines["interpreter"])
            self.assertEqual(set(row["hardware"]), {"sv", "v", "gates", "rtlil"})
            self.assertEqual(row["hardware"].keys(), row["outputs"].keys())
            for cost in row["hardware"].values():
                if case.name == "StoredFifo":
                    self.assertEqual(cost["ready_depth"], 1 if variant == "fault" else 2)
                elif case.name == "GrantPair":
                    self.assertEqual(cost["ready_depth"], 1 if variant == "fault" else None)
                elif case.name == "LevelMonitor":
                    self.assertEqual(cost["flops"], 5)
        self.assertEqual(counts, dict(passed=14, detected=3, E_TARGET=6))
        self.assertEqual(len(self.report["refusals"]), 9)
        for key, code in dict(stale="E_STALE_MAP", unbound="E_IMPORT", overlap="E_LIBRARY").items():
            self.assertIn(code, self.report["refusals"][key])


class Corrected(Archive):
    snapshot = Path(__file__).resolve().parents[1] / "stage78mask/after22.json"
    rc1 = False

    def test_only_merge_clients_changed(self):
        old = json.loads(Archive.snapshot.read_bytes())
        self.assertEqual(self.report["refusals"], old["refusals"])
        self.assertEqual({k for k, v in self.report["files"].items() if v != old["files"][k]},
                         {"stdlib/trial/XMaskMerge.xum"})
        for key, row in self.rows.items():
            before = old["cases"][key]
            affected = key.startswith("MaskedPick_") and row["variant"] != "explicit"
            self.assertEqual(set(before), set(row))
            self.assertEqual({k for k, value in row.items() if value != before[k]},
                             {"sources", "hardware", "outputs"} if affected else set(), key)
        self.assertEqual(sha256(self.snapshot.read_bytes()).hexdigest(),
                         "b50b5ddc6e0814a8404d64de7099d8f08030183d1d63664941788db5218b5c44")
