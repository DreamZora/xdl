"""Hand-timed faults invisible to a generic AXI channel checker."""
import unittest

from .. import INPUTS, OUTPUTS
from . import check as channels
from .task import check

SRC, DST = 0x80004FF8, 0x80005FF8
LOW, HIGH = 0x77665544, 0xDE332211
START = dict(start=1, src=SRC, dst=DST, length=7)
READ = dict(busy=1, rready=1)
ADDRESS = dict(busy=1, arvalid=1, araddr=SRC, arlen=1, arsize=2, arburst=1)
AW = dict(awvalid=1, awaddr=DST, awlen=1, awsize=2, awburst=1)
FIRST = dict(busy=1, wvalid=1, wdata=LOW, wstrb=15)
LAST = dict(busy=1, wvalid=1, wdata=HIGH, wstrb=7, wlast=1)
WAIT = dict(busy=1, bready=1)
DONE = dict(done=1, irq=1)
ERROR = dict(error=1, irq=1)


def schedule(*steps):
    rows = []
    previous = None
    for inputs, post in ((dict(rst=1), {}), *steps):
        out = dict.fromkeys(OUTPUTS, 0) | post
        rows.append((dict.fromkeys(INPUTS, 0) | inputs, out, previous))
        previous = out
    return rows


def copy(*, resp=0):
    # The second START overwrites neither address. Both W beats precede AW.
    return schedule((START, ADDRESS), (dict(arready=1), READ),
                    (dict(rvalid=1, rdata=LOW), READ),
                    (dict(rvalid=1, rlast=1, rdata=HIGH), AW | FIRST),
                    (dict(wready=1), AW | LAST), (dict(wready=1), AW | dict(busy=1)),
                    (dict(awready=1, start=1, ack=1), WAIT), ({}, WAIT),
                    (dict(bvalid=1, bresp=resp), ERROR if resp else DONE),
                    (START, ERROR if resp else DONE), (dict(ack=1), {}))


def changed(rows, n, **fields):
    # Change one complete cycle. The same value appears after n and before n+1.
    rows = list(rows)
    inputs, post, pre = rows[n-1]
    rows[n-1] = inputs, post | fields, pre
    if n < len(rows):
        inputs, post, pre = rows[n]
        rows[n] = inputs, post, pre | fields
    return rows


class Task(unittest.TestCase):
    def test_results_follow_response_and_ack(self):
        for resp in (0, 2, 3):
            result = check(copy(resp=resp))
            self.assertEqual(result["starts"], 1)
            self.assertEqual(result["acks"], 1)
            self.assertEqual(result["done"], int(not resp))
            self.assertEqual(result["write_errors"], int(bool(resp)))

    def test_illegal_range_is_rejected_without_bus_activity(self):
        for command in (dict(START, length=0), dict(START, src=DST), dict(START, src=SRC+1)):
            rows = schedule((command, ERROR), ({}, ERROR))
            self.assertEqual(check(rows)["invalid"], 1)
            with self.assertRaisesRegex(ValueError, "sample 2 after awvalid"):
                check(changed(rows, 2, **AW))

    def test_early_irq_guard_write_missing_byte_or_changed_data(self):
        # The altered masks are legal low prefixes, and the faulty address
        # is aligned. Every fault preserves channel-level safety.
        probes = (
            (9, dict(irq=1), "irq"),
            (9, DONE, "done"),
            (6, dict(wstrb=15), "wstrb"),
            (6, dict(wstrb=3), "wstrb"),
            (6, dict(wdata=HIGH^1), "wdata"),
            (5, dict(awaddr=DST-4), "awaddr"),
        )
        for n, fields, pin in probes:
            with self.subTest(n=n, fields=fields):
                rows = copy()
                for sample in range(n, 8 if pin == "awaddr" else n+1):
                    rows = changed(rows, sample, **fields)
                channels(rows)
                with self.assertRaisesRegex(ValueError, f"sample {n} after {pin}:"):
                    check(rows)

    def test_read_error_drains_before_result(self):
        rows = schedule((START, ADDRESS), (dict(arready=1), READ),
                        (dict(rvalid=1, rresp=2), READ), ({}, READ),
                        (dict(rvalid=1, rlast=1), ERROR))
        self.assertEqual(check(rows)["read_errors"], 1)
        with self.assertRaisesRegex(ValueError, "sample 4 after irq"):
            check(changed(rows, 4, irq=1))
        with self.assertRaisesRegex(ValueError, "sample 6 after awvalid"):
            check(changed(rows, 6, **AW))

    def test_reset_wins_over_pending_write_response(self):
        rows = copy()[:9] + [(dict(rst=1, bvalid=1), dict.fromkeys(OUTPUTS, 0), WAIT)]
        stats = check(rows)
        self.assertEqual((stats["cancelled"], stats["done"]), (1, 0))
        self.assertEqual(stats["protocol"]["cancelled"], dict(read=0, write=1))
