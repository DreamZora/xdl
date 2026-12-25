import unittest

from .oracle import BURST, DIGEST, DIVISORS, WORDS, fingerprint, schedule


class OracleTests(unittest.TestCase):
    def test_inventory(self):
        self.assertEqual(fingerprint(), DIGEST)
        self.assertEqual(set(BURST), set(range(256)))

    def test_each_symbol_including_lsb_and_stop(self):
        for div in DIVISORS:
            case = schedule("frames", div)
            self.assertEqual(case.frames, [(3 + i * 10 * div, b) for i, b in enumerate(WORDS)])
            bits = "0000000001" "0111111111" "0101010101" "0110001011"
            self.assertEqual("".join(str(r[-1]) for r in case.expected),
                             "11" + "".join(b * div for b in bits) + "111")
            self.assertEqual(case.counts["full_exchange"], 1)

    def test_stalled_sender_holds_byte_and_queue_retires_at_full_capacity(self):
        for div in DIVISORS:
            case = schedule("burst", div)
            self.assertEqual(case.counts["complete"], 256)
            self.assertEqual(case.counts["full_exchange"], 253)
            self.assertGreater(case.counts["stalled"], 0)
            accepted = []
            for i, (pins, row) in enumerate(zip(case.inputs, case.expected)):
                if pins["valid_in"]:
                    if row[0]:
                        accepted.append(pins["data_in"])
                    else:
                        self.assertEqual(pins, case.inputs[i+1])
            self.assertEqual(accepted, list(BURST))
            self.assertEqual(accepted, [byte for _, byte in case.frames])

    def test_reset_cancels_active_frame_and_two_pending_words(self):
        for div in DIVISORS:
            case = schedule("reset", div)
            t = 4 + 4 * div
            self.assertEqual(case.inputs[t-1], dict(rst=1, valid_in=1, data_in=0xde))
            self.assertEqual(case.expected[t-1], (0, 0, 1, 1))
            self.assertEqual(case.location(t), "reset/idle")
            self.assertEqual(case.counts["cancelled"], 3)
            self.assertEqual(case.counts["complete"], 2)
            self.assertEqual(case.frames[1:], [(t+2, 0x5a), (t+2+10*div, 0xc7)])

    def test_short_stop_is_localized_before_the_next_start(self):
        for div, sample in ((3, 32), (8, 82)):
            case = schedule("fault", div)
            rows = case.expected.copy()
            rows[sample-1] = (*rows[sample-1][:3], 0)
            rows[sample] = (1, 0, 1, 0)
            with self.assertRaisesRegex(ValueError, f"sample={sample} frame=1 bit=stop "
                                        f"tick={div}/{div} after tx expected=1 actual=0"):
                case.verify(rows)
            first = schedule("first", div)
            self.assertEqual(first.expected, case.expected[:sample+1])

    def test_reject_incomplete_unknown_wrong_order_and_stale_trace(self):
        case = schedule("frames", 3)
        for rows in (case.expected[:-1], case.expected + [(0, 0, 0, 0)],
                     [(None, None, True, 1)] + case.expected[1:],
                     [(None, None, 1, None)] + case.expected[1:], case.expected[::-1]):
            with self.assertRaises(ValueError):
                case.verify(rows)
