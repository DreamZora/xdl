import unittest
from collections import Counter

from . import compare, expected, packed, socket, stimulus


class Oracle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, _ = stimulus()

    def test_socket_and_delayed_writes(self):
        self.assertEqual(socket()["rx_clk"], "61")
        self.assertEqual(packed(33959), 50481)
        stats = Counter()
        values = {i: (pins, ports) for i, _, pins, ports in expected(self.rows, False, stats)
                  if i in (118, 338, 390, 397, 398)}
        self.assertEqual(stats, dict(rx_edges=3088, reads=2586, writes=405, collisions=322,
                                     forwarded=321, prior_write_at_reset=1))
        # Bypass uses the previous sample before the physical RAM contains it.
        self.assertEqual(values[118][1]["RDATA"], 0)
        self.assertEqual(values[118][0]["observed"], 47837)
        self.assertEqual(values[338][1]["WCLKE"], 0)
        self.assertEqual(values[390][0]["observed"], 33959)
        self.assertEqual(values[397][1]["WDATA"], packed(23163))
        self.assertEqual(values[398][0]["observed"], 0)
        self.assertEqual(values[398][1]["RDATA"], packed(33959))

    def test_first_applied_reset_checked(self):
        # A known TX bit must be checked even while the RX domain is unknown.
        trace = ("1 0011110001001000110101000000001 1000000000000000000000000000000000 "
                 "001100000000000101111111111111111000000000000000000000000000xxxxxxxxxxxxxxxx\n"
                 "2 1011110001001000110101000000001 1000000000000000000000000000000000 "
                 "001100000000000101111111111111111000000000000000000000000000xxxxxxxxxxxxxxxx\n")
        self.assertEqual(compare(self.rows[:2], trace)["checked_pin_bits"], 6)
        with self.assertRaisesRegex(ValueError, "ready mismatch at 2"):
            compare(self.rows[:2], trace.replace("001 10000", "001 x0000"))
        with self.assertRaisesRegex(ValueError, "RCLKE mismatch at 1"):
            compare(self.rows[:2], trace.replace("000 001100", "000 001000", 1))
        with self.assertRaises(ValueError):
            compare(self.rows[:3], trace)
