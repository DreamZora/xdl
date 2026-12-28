"""Offline checks for the archive, component boundaries and example."""

from collections import Counter, deque
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage7d.measure import digest
from .__main__ import inventory
from .cases import LIB, arbiter, buffer, cases, example, signed
from .replay import plans, prepare


class TrialTests(unittest.TestCase):
    historical = True
    archive = Path(__file__).with_name("results.json")

    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(cls.archive.read_text())

    def test_sources_and_coverage(self):
        self.assertFalse(self.report["quick"])
        self.assertEqual(self.report["files"], inventory(self.historical))
        self.assertEqual(len(inventory(self.historical)), 9)
        rows = self.report["cases"]
        self.assertEqual(len(rows), 32)
        self.assertEqual(Counter(r["interpreter"] for r in rows.values()),
                         dict(passed=25, detected=7))
        self.assertEqual(Counter(r["orc"] for r in rows.values()),
                         dict(passed=19, detected=5, E_TARGET=8))
        self.assertEqual(sum(r["rows"] for r in rows.values() if r["orc"] == "passed"), 4203)
        self.assertEqual(sum(r["rows"] for r in rows.values() if not r["first_difference"]), 5709)
        self.assertEqual(Counter(self.report["refusals"].values()),
                         dict(E_PARAM=7, E_CONSTRAINT=4, E_CDC=1))

    def test_vectors_and_first_differences(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for case, mutated in plans():
                key = case.key + ("_fault" if mutated else "")
                with self.subTest(key=key):
                    command, fault = prepare(work, "unused", case, mutated, historical=self.historical)
                    result = self.report["cases"][key]
                    self.assertEqual(result["rows"], len(case.vectors))
                    self.assertEqual(result["source"], digest(work / command[1]))
                    self.assertEqual(result["vectors"], digest(work / "vectors.jsonl"))
                    self.assertEqual(result["first_difference"], list(fault) if fault else None)
                    self.assertEqual(set(result["hardware"]), {"sv", "v", "rtlil", "gates"})
                    status = "detected" if mutated else "passed"
                    self.assertEqual(result["interpreter"], status)
                    if case.name in ("XLevelSync", "XFifo") or case.key == "XExtend_W65_E64":
                        status = "E_TARGET"
                    self.assertEqual(result["orc"], status)

    def test_costs(self):
        for case in cases():
            for target, cost in self.report["cases"][case.key]["hardware"].items():
                with self.subTest(case=case.key, target=target):
                    bits = case.state_bits
                    if case.name == "XFifo":
                        depth = case.params["D"]
                        if depth == 1:
                            bits -= 2
                        elif target != "gates":
                            bits += (depth-1).bit_length()
                    self.assertEqual(cost["flops"], bits)
                    self.assertLessEqual(cost["depth"], cost["combinational"])
                    if "ready_out" in case.inputs:
                        self.assertEqual(cost["ready_depth"], 1)
                    if case.name == "XExtend":
                        self.assertEqual(cost["combinational"], 0)
        fault = self.report["cases"]["XFifo_W8_D3_fault"]
        self.assertTrue(all(row["ready_depth"] is None for row in fault["hardware"].values()))

    def test_arbiter_lock_and_rotation(self):
        rows = arbiter(8).vectors
        self.assertEqual([before["source_b"] for _, _, before in rows[1:9]], [0, 1]*4)
        self.assertEqual([before["source_b"] for _, _, before in rows[10:14]], [1, 1, 1, 0])
        for (pins, _, before), (following, _, later) in zip(rows[1:], rows[2:]):
            if pins["rst"] or following["rst"]:
                continue
            if before["offer"] and not pins["sink_ready"]:
                for key in ("offer", "source_b", "payload"):
                    self.assertEqual(later[key], before[key])

    def test_buffer_visibility(self):
        stored, fifo = buffer(8), buffer(8, 1)
        exposed = False
        for slot, queue in zip(stored.vectors, fifo.vectors, strict=True):
            self.assertEqual(slot[0], queue[0])
            for left, right in zip(slot[1:], queue[1:], strict=True):
                for key in ("ready_in", "valid_out"):
                    self.assertEqual(left[key], right[key])
                if left["valid_out"]:
                    self.assertEqual(left["data_out"], right["data_out"])
                else:
                    self.assertEqual(right["data_out"], 0)
                    exposed |= left["data_out"] != 0
        self.assertTrue(exposed)

    def test_example(self):
        pending = deque()
        for n, (pins, after, before) in enumerate(example().vectors):
            ready = pins["ready_out"]

            def check(view):
                self.assertEqual(view["ready_in"], int(not pending or ready))
                self.assertEqual(view["valid_out"], int(bool(pending)))
                self.assertEqual((view["data_out"], view["clipped"]), pending[0] if pending else (0, 0))

            if n:
                check(before)
            if pins["rst"]:
                pending.clear()
            else:
                if pending and ready:
                    pending.popleft()
                if pins["valid_in"] and not pending:
                    x = signed(pins["data_in"], 10)
                    y = min(127, max(-128, x))
                    pending.append((y % 1024, int(x != y)))
            check(after)
        self.assertFalse(pending)

    def test_events_and_recovery(self):
        rows = next(c.vectors for c in cases() if c.name == "XLevelSync")
        path = LIB.parent / "examples/clocks/level.jsonl"
        original = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual(original, [dict(inputs=p, expect=e) for p, e in rows])
        steps = self.report["edits"]
        self.assertEqual([r["step"] for r in steps],
                         ["base", "hit", "edit", "broken", "repair", "restore"])
        self.assertEqual(steps[3]["diagnostic"]["instance"], "LimitStage.slot")
        self.assertEqual(steps[4]["rebuilt"], [])
        self.assertEqual(steps[2]["rebuilt"], ["LimitStage", "XStored$W$9"])
        self.assertEqual(steps[5]["rebuilt"], steps[2]["rebuilt"])


class NarrowFixTests(TrialTests):
    historical = "rc1"
    archive = Path(__file__).resolve().parents[1] / "narrow_fix/current13.json"


class UpdatedTrialTests(TrialTests):
    historical = False
    archive = Path(__file__).resolve().parents[1] / "stage78mask/after13.json"
