"""Independent spot checks for startup, propagation delays and ticket ordering."""
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.replay import pack, prepare
from . import DUT, export, reference


class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events, cls.stats = reference()

    def test_first_ticket_and_restart(self):
        for n, want in [(1, "xxxxxxxxxxxx"), (2, "1x000xxx000x"), (6, "100000000000"),
                        (10, "100010000100"), (14, "100010000000"), (22, "110010000000"),
                        (26, "100010010000"), (34, "100010010000"),
                        # Local restart asserted, sampled, then peer blocks and releases.
                        (49, "000010010010"), (50, "000000010010"), (54, "000000010010"),
                        (58, "000000010011"), (82, "000000010011"), (86, "000000010010"),
                        (90, "000000010010"), (94, "100000010000"), (114, "100010010100")]:
            self.assertEqual(pack(self.events[n-1][1], DUT.outputs, True), want, n)

    def test_actual_handoffs_from_prior_outputs(self):
        # Reconstruct transfers from the port-level calendar, without the
        # internal model's flight states. No data moves in a paused domain.
        tickets = self.stats["tickets"]
        accepted, delivered = [], []
        for n, ((i, prev), (j, _)) in enumerate(zip(self.events, self.events[1:]), 2):
            if not i["tx_clk"] and j["tx_clk"] and not j["tx_rst"] and j["offer"] and prev["ready"]:
                self.assertEqual(prev["tx_busy"], 0)
                accepted.append(n)
            if not i["rx_clk"] and j["rx_clk"] and not j["rx_rst"] and j["take"] and prev["pending"]:
                self.assertEqual(prev["rx_busy"], 0)
                delivered.append(n)
        self.assertEqual(accepted, [t["accepted"] for t in tickets])
        self.assertEqual(delivered, [t["delivered"] for t in tickets])
        self.assertEqual([t["number"] for t in tickets], list(range(1, 223)))
        for prior, nxt in zip(tickets, tickets[1:]):
            self.assertLess(prior["credited"], nxt["launched"])

    def test_coverage(self):
        for side in ("t", "r", "tr"):
            for phase in ("idle", "outbound", "sampled", "visible", "returning", "credited_sample",
                          "drained_even", "drained_odd"):
                self.assertGreater(self.stats["interrupts"][side+"_"+phase], 0)
        self.assertEqual(self.stats["counts"]["full_restart"], 144)
        for side, count in (("tx", 88), ("rx", 73)):
            stats = self.stats[side]
            self.assertEqual(stats["issued"] + stats["reissued"], count)
            self.assertEqual(stats["completed"], count)
            self.assertEqual(stats["reissued"], 10)
            self.assertGreater(stats["wait_peer"], 0)

    def test_clock_samples(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            export(work, self.events)
            plan = json.loads((work / "contract.json").read_bytes())
            self.assertEqual((plan["warmup"], plan["events"]), (0, 33132))
            with (work / "vectors.jsonl").open("rb") as rows:
                actual = prepare(plan, rows, StringIO(), StringIO())
            self.assertEqual(actual, dict(tx_clk=dict(edge="rising", checked=4235),
                                          rx_clk=dict(edge="rising", checked=3845)))
            self.assertEqual(self.stats["counts"]["both"], 2605)
