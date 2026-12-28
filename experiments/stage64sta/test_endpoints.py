"""Check the independent logic cone expectations without running synthesis."""
from collections import Counter
import unittest

from .endpoints import CLOCK, CROSSINGS, QUEUE, RX, TX, expected


class Endpoints(unittest.TestCase):
    def test_support(self):
        pairs = expected()
        states = TX + RX
        self.assertEqual(len(pairs), 77)
        self.assertCountEqual({a for a, _ in pairs}, (*states, "tx_rst", "rx_rst", "offer", "take"))
        self.assertEqual(Counter((a in states, b in states) for a, b in pairs),
                         {(False, True): 23, (True, True): 42, (True, False): 12})
        self.assertEqual({p for p in pairs if CLOCK[p[0]] != CLOCK[p[1]]}, CROSSINGS)
        for reset, group in (("tx_rst", TX), ("rx_rst", RX)):
            self.assertCountEqual([b for a, b in pairs if a == reset], group)

    def test_no_bypass_or_full_replacement(self):
        def launches(target):
            return {a for a, b in expected() if b == target}

        self.assertCountEqual(launches("ready"), QUEUE)
        self.assertCountEqual(launches("link.req[0]"), (*QUEUE, "link.req[0]", "link.confirmed[0]", "tx_rst"))
        for bit in QUEUE:
            self.assertCountEqual(launches(bit), (*QUEUE, "link.req[0]", "link.confirmed[0]", "offer", "tx_rst"))
