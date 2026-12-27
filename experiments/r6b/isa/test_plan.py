"""Offline checks for the hand-derived schedule, including trap prefixes."""
import unittest

from ...rv32.contract import BASE, SIZE
from ...rv32.isa.cases import stops
from . import PROFILES, schedule


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.cases = {case.name: case for case in stops()}

    def test_held_prefetch(self):
        case = self.cases["ebreak"]
        rows = schedule(case, True, "held")
        index, = [i for i, (_, _, pre) in enumerate(rows[1:], 1) if pre["retire"]]
        self.assertEqual([(p["req_ready"], pre["retire"], pre["fetch"], pre["addr"])
                          for p, _, pre in rows[index:index+3]],
                         [(0, 1, 1, BASE+4), (0, 0, 1, BASE+4), (1, 0, 1, BASE+4)])

    def test_redirect_then_failed_fetch(self):
        rows = schedule(self.cases["fetch_end"], True, "held")
        replies = [p["rsp_error"] for p, _, _ in rows if p["rsp_valid"]]
        # The third response is a killed fetch, the fourth causes the trap.
        self.assertEqual(replies, [0, 0, 1, 1])
        _, after, pre = rows[-1]
        self.assertEqual((pre["trap"], pre["insn"]), (1, 0))
        self.assertEqual((after["mepc"], after["mtval"], after["mcause"]),
                         (BASE+SIZE, BASE+SIZE, 1))

    def test_adjacent_response_delays(self):
        # Replay a redirect so the killed word and failed target both pay
        # exactly the same extra cycles as every other fetch on either core.
        for pipe in (False, True):
            for delay in (21, 22):
                rows = schedule(self.cases["fetch_end"], pipe, f"wait{delay}")
                offers = [i for i, (_, _, pre) in enumerate(rows) if pre["req_valid"]]
                accepts = [i for i, (p, _, _) in enumerate(rows) if p["req_ready"]]
                replies = [i for i, (p, _, _) in enumerate(rows) if p["rsp_valid"]]
                self.assertEqual(len(offers), 4 if pipe else 3)
                self.assertEqual(offers, accepts)
                self.assertEqual(replies, [i + 1 + delay for i in accepts])
                self.assertEqual([rows[i][0]["rsp_error"] for i in replies],
                                 [0] * (len(offers) - 1) + [1])

    def test_fence_and_environment(self):
        case = self.cases["fence_fields"]
        for pipe in (False, True):
            rows = schedule(case, pipe, "fast")
            self.assertEqual([b["req_valid"] for _, _, b in rows if b["retire"]], [0, 0])
            self.assertEqual(rows[-1][1]["mcause"], 3)

    def test_all_stops(self):
        self.assertEqual(len(self.cases), 26)
        for name, case in self.cases.items():
            for pipe in (False, True):
                for profile in PROFILES:
                    rows = schedule(case, pipe, profile)
                    self.assertEqual(sum(pre["trap"] for _, _, pre in rows), 1, name)
                    self.assertEqual(sum(pre["retire"] for _, _, pre in rows), len(case.commits), name)
                    self.assertEqual(rows[-1][1]["addr"], BASE)
