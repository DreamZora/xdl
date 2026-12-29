"""Recheck the archived inputs, coverage and hardware costs without tool binaries."""
from collections import Counter, deque
from hashlib import sha256
import json
from unittest import TestCase

from experiments.legacy_release import source as v1_source
from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from .__main__ import REPORT, builds
from .oracle import PARAMS, encoder, stream, uart
from .projects import FAULTS, FILES


class Queues(TestCase):
    def test_inventory(self):
        report = json.loads(REPORT.read_text())
        self.assertEqual(report["library"], {str(p): digest(v1_source(p)) for p in FILES})
        runs = report["runs"]
        self.assertEqual(set(runs), {build.key for build in builds()})
        self.assertEqual(Counter(r["orc"] for r in runs.values()),
                         {"passed": 9, "detected": 4, "memory_rejected": 8})
        self.assertEqual(len(report["errors"]), 14)
        for build in builds():
            row, case = runs[build.key], build.case
            self.assertEqual(row["edges"], len(case.vectors))
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual(set(row["hardware"]), {"sv", "v", "rtlil", "gates"})
            if build.variant == "fault":
                fault = list(FAULTS[case.name][-1])
                index, _, pin, wanted, wrong = fault
                self.assertEqual(case.vectors[index-1][1][pin], wanted)
                self.assertNotEqual(wanted, wrong)
                self.assertEqual(row["first_difference"], fault)
                for seen in row["hardware"].values():
                    self.assertEqual(seen, fault)
                continue
            for cost in row["hardware"].values():
                p = case.params
                if case.name == "XSyncFifo":
                    self.assertEqual(cost["ready_depth"], 1)
                if case.name == "XSkid":
                    self.assertIsNone(cost["ready_depth"])
                    self.assertEqual(cost["flops"], p["W"]+1)
                if case.name == "XDelay":
                    self.assertEqual(cost["flops"], (p["W"]+1)*p["N"])
                if case.name == "XJoin2":
                    self.assertEqual(cost["flops"], p["A"]+p["B"]+2)
                if case.name == "XFork2":
                    self.assertEqual(cost["flops"], p["W"]+2)

    def test_flow(self):
        for name, configs in PARAMS.items():
            for p in configs:
                rows = stream(name, p).vectors
                for x, after, before in rows:
                    if x["rst"]:
                        continue
                    if name == "XDelay" and not x["advance"]:
                        self.assertEqual(after, before)
                    for pin, valid in before.items():
                        if pin.startswith("valid_") and valid and not x.get("ready_"+pin[6:], 1):
                            self.assertEqual(after[pin], 1)
                            self.assertEqual(after["data_"+pin[6:]], before["data_"+pin[6:]])
                if name == "XSyncFifo":
                    self.assertEqual({after["used"] for _, after, _ in rows}, set(range(p["D"]+1)))
                    self.assertTrue(any(b["used"] == p["D"] and b["ready_in"] and x["valid_in"]
                                        and x["ready_out"] and not x["rst"] and a["used"] == p["D"]
                                        for x, a, b in rows))
                if name == "XSkid":
                    self.assertTrue(any(x["valid_in"] and x["ready_out"] and b["valid_out"]
                                        and b["ready_in"] and not x["rst"] for x, _, b in rows))

    def test_tap_deliveries(self):
        # Check only end-to-end input and delivery order, ignoring internal timing.
        a, b, log, sums = deque(), deque(), deque(), deque()
        totals = Counter()
        for x, _, out in stream("SampleTap", {}).vectors:
            if x["rst"]:
                for q in (a, b, log, sums):
                    q.clear()
                continue
            for side, q in (("a", a), ("b", b)):
                if x["valid_"+side] and out["ready_"+side]:
                    q.append(x["data_"+side])
                    totals[side] += 1
            if a and b:
                u, v = a.popleft(), b.popleft()
                log.append(u*256 + v)
                sums.append((u + v) % 256)
            for side, q in (("log", log), ("sum", sums)):
                if out["valid_"+side] and x["ready_"+side]:
                    self.assertEqual(q.popleft(), out["data_"+side])
                    totals[side] += 1
        self.assertEqual(totals, dict(a=224, b=223, log=210, sum=205))
        self.assertFalse(a or b or log or sums)

    def test_real_projects(self):
        _, counts = uart()
        self.assertEqual(counts["burst"]["complete"], 256)
        self.assertEqual(counts["burst"]["full_exchange"], 253)
        self.assertEqual(counts["reset"]["cancelled"], 3)
        _, counts = encoder()
        self.assertEqual(counts["peak_runs"], 5)
        self.assertEqual(counts["discarded_bytes"], 3)
        self.assertEqual(counts["runs_out"], 206)
        self.assertEqual(counts["frames_out"], 39)
