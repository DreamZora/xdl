"""Independent spot checks of protocol phases and exported clock samples."""
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.replay import pack, prepare
from . import DUT, export, reference


class BufferedMeter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events, cls.stats = reference()

    def test_local_reset_and_stalls(self):
        for n, value in (
            (1, "xxxxxxxxxx"), (2, "1x000xxx00"), (6, "1000000000"),
            (10, "1000100001"), (14, "1001000001"), (22, "0010000011"),
            (46, "0010000011"), (50, "0110000011"), (74, "0110000011"),
            (78, "0010000111"), (98, "0010000111"), (102, "1010000110"),
            (110, "1110000110"), (114, "1010001010"),
            (194, "1000010000"), (198, "1000000000"), (238, "1001000001"),
            (242, "1000000000"), (334, "0110000011"), (338, "0010000011"),
            (342, "1000000000"), (394, "1000000100"), (398, "1000000000"),
            (13052, "1011011000"),
        ):
            self.assertEqual(pack(self.events[n - 1][1], DUT.outputs, True), value, n)

    def test_transfer_balance(self):
        stats = self.stats
        self.assertEqual(stats["accepted"], 168)
        self.assertEqual(stats["accepted"], stats["delivered"] + 16 + 3)
        self.assertEqual(stats["launches"], stats["delivered"] + 3)
        self.assertEqual(stats["credits"], stats["delivered"] - 2)
        self.assertEqual([stats["cancel_" + name] for name in
                          ("queued", "flight", "credit", "outbound", "sampled", "visible",
                           "returning", "return_sampled")], [16, 3, 2, 1, 1, 1, 1, 1])
        self.assertEqual([stats[k] for k in ("blocked_offer", "blocked_take", "full_pop_refused",
                                             "push_pop", "empty_push", "send_wraps", "receive_wraps")],
                         [701, 26, 106, 8, 9, 17, 17])

    def test_stable_setup_and_zero_warmup(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            export(work, self.events)
            plan = json.loads((work / "contract.json").read_bytes())
            self.assertEqual((plan["warmup"], plan["events"]), (0, 13052))
            with (work / "vectors.jsonl").open("rb") as rows:
                checked = prepare(plan, rows, StringIO(), StringIO())
            self.assertEqual(checked, dict(tx_clk=dict(edge="rising", checked=1230),
                                           rx_clk=dict(edge="rising", checked=1039)))
            self.assertEqual(self.stats["both"], 410)
