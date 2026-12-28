"""Protocol violations must be detected even when the datapath is idle."""
import json
import unittest

from ..stage64flow import reference
from . import Violation, inspect


def encode(inputs, outputs):
    return (json.dumps(dict(inputs=inputs, expect=outputs)) + "\n").encode()


class ResetGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events, _ = reference()
        cls.complete = [encode(*e) for e in cls.events]

    def reject(self, rows, n, code):
        with self.assertRaises(Violation) as caught:
            inspect(rows)
        self.assertEqual((caught.exception.event, caught.exception.code), (n, code))

    def change(self, n, where, **values):
        rows = self.complete[:n]
        row = json.loads(rows[-1])
        row[where].update(values)
        rows[-1] = json.dumps(row).encode()
        return rows

    def test_repeated_levels_do_not_discharge_reset(self):
        # The sender's clock stays high, the receiver has not seen an edge.
        stop = self.complete[:2] + [self.complete[1]] * 257
        stats = inspect(stop + self.complete[2:13])
        self.assertEqual(stats["edges"], dict(tx=2, rx=2))
        self.assertEqual(stats["accepted"], 1)
        self.assertEqual(stats["outstanding"], 1)
        self.reject(stop, 260, "E_INCOMPLETE")
        for rst in ("tx_rst", "rx_rst"):
            early = self.change(3, "inputs", **{rst: 0})[-1]
            self.reject(stop + [early], 260, "E_EARLY")
        self.reject(self.change(6, "inputs", tx_rst=0), 6, "E_EARLY")
        self.reject(self.change(3, "expect", received=0), 3, "E_HOLD")

    def test_partial_release_and_truncation(self):
        self.reject([], 1, "E_INCOMPLETE")
        self.reject(self.change(1, "inputs", rx_rst=0), 1, "E_START")
        self.reject(self.change(1, "inputs", tx_clk=1), 1, "E_START")
        self.reject(self.complete[:11], 12, "E_INCOMPLETE")
        self.reject(self.change(11, "inputs", tx_rst=1), 11, "E_UNPAIRED")
        self.reject(self.change(10, "inputs", take=0), 10, "E_SETUP")
        # A reset pulse between edges cannot clear either domain.
        self.reject(self.complete[:193] + [self.complete[191]], 194, "E_EARLY")
        self.reject(self.change(194, "inputs", rx_rst=0), 194, "E_EARLY")
        self.reject(self.change(195, "inputs", tx_rst=0), 195, "E_EARLY")

    def test_handshake_and_clear(self):
        self.reject(self.change(2, "expect", queued=1), 2, "E_CLEAR")
        self.reject(self.change(10, "expect", queued=0), 10, "E_QUEUE")
        self.reject(self.change(10, "expect", sent=0), 10, "E_ACCEPT")
        self.reject(self.change(10, "expect", ready=None), 10, "E_UNKNOWN")
        self.reject(self.change(54, "expect", pending=0), 54, "E_PENDING")
        self.reject(self.change(78, "expect", received=0), 78, "E_DELIVER")
        self.reject(self.change(194, "expect", sent=2), 194, "E_CLEAR")
        self.reject(self.change(338, "expect", received=1), 338, "E_CLEAR")
        self.reject(self.change(350, "expect", pending=1), 350, "E_BALANCE")

    def test_bad_vectors(self):
        self.reject(self.change(2, "inputs", tx_clk=True), 2, "E_VECTOR")
        self.reject(self.change(2, "expect", ready="1"), 2, "E_VECTOR")
        self.reject(self.change(2, "expect", extra=1), 2, "E_VECTOR")
        self.reject([b'{"inputs":0,"inputs":0}\n'], 1, "E_VECTOR")
