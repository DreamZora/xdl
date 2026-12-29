"""Pin-level protocol checks independent of device address maps."""
import json
from unittest import TestCase

from experiments.axi_lite import protocol
from experiments.mcu.bridge import check_apb
from experiments.r5.targets import rows
from .ahb_lite.oracle import sensor_rows
from .apb import bridge_case, basic
from .monitor import check_ahb, trace


class Monitors(TestCase):
    def test_ahb(self):
        self.assertEqual(check_ahb(rows()),
                         dict(accepted=116, completed=113, cancelled=3, errors=4, waits=63))
        counts = check_ahb(sensor_rows())
        self.assertEqual((counts["errors"], counts["waits"]), (4, 28))

    def test_error_length_and_drain(self):
        actual = list(rows())
        index = next(i for i, (_, _, old) in enumerate(actual) if old["hresp"])
        for n, change, message in ((index, {"hready": 1}, "missing first ERROR"),
                                   (index+1, {"hresp": 0}, "expected final ERROR")):
            bad = actual.copy()
            start, end, old = bad[n]
            bad[n] = start, end, old | change
            with self.assertRaisesRegex(ValueError, f"sample {n+1}: {message}"):
                check_ahb(bad)
        with self.assertRaisesRegex(ValueError, "drained"):
            check_ahb(actual[:index+1])

    def test_read_observations_not_expectations(self):
        _, _, events, expected = bridge_case(basic.Timer)
        stimuli = [json.dumps(dict(inputs=p, expect={})) for p, _, _ in events]
        replies = [json.dumps(dict(sample=i, after=new, before=old if i > 1 else None))
                   for i, (_, new, old) in enumerate(events, 1)]
        replies.append(json.dumps(dict(samples=len(events), status="ok")))
        actual = trace(stimuli, replies)
        self.assertEqual(protocol.check(actual), expected["axi"])
        self.assertEqual(check_apb(actual), expected["apb"])
        for bad in (replies[1:], replies[:-1], replies + replies[:1]):
            with self.assertRaises(ValueError):
                trace(stimuli, bad)
