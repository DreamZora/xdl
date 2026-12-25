from hashlib import sha256
import json
import unittest

from .oracle import SOURCES, score, stimulus, vectors


class Contract(unittest.TestCase):
    def test_two_rates(self):
        digests = {
            3: "5136dac2c46fcfe4e553fca66d4c3f1fe6c042f0efe4b59629b4c8600b5df470",
            8: "e2305dacf3f06db6100c0e92b18f45d3f727493c586b5b47714dcb75ad60e9f6",
        }
        for div, expected in digests.items():
            rows = list(vectors(div))
            raw = json.dumps(rows, separators=(",", ":"), sort_keys=True)
            self.assertEqual(sha256(raw.encode()).hexdigest(), expected)
            result = score(rows, div)
            self.assertEqual(result["accepted"], [list(range(72)), list(range(128, 199))])
            self.assertEqual(result["dropped"], [[4, 5, 6, 7], [132, 133, 134]])
            self.assertEqual([len(x) for x in result["completed"]], [68, 68])
            self.assertEqual(result["longest_stall"], 10*div-1)
            self.assertEqual(result["simultaneous"], 132)
            self.assertGreaterEqual(result["alternations"], 124)

    def test_pending_offer_and_serial_faults(self):
        rows = list(vectors())
        rows[9][1]["source_b"] = 1
        with self.assertRaisesRegex(ValueError, "unstable offer at 10"):
            score(rows)
        rows = list(vectors())
        rows[8][2]["tx"] ^= 1
        with self.assertRaisesRegex(ValueError, "bad frame ending at 33"):
            score(rows)
        with self.assertRaisesRegex(ValueError, "unfinished"):
            score(list(vectors())[:-1])

    def test_reject_source_changing_during_stall(self):
        rows = list(vectors())
        rows[11][0]["data_b"] += 1
        with self.assertRaisesRegex(ValueError, "source b changed under backpressure"):
            score(rows)

    def test_detect_repeated_grant(self):
        rows = list(vectors())
        # First two grants of the simultaneous burst must go to A, then B.
        self.assertEqual(rows[246][1]["source_b"], 1)
        rows[246][1].update(source_b=0, payload=5)
        with self.assertRaisesRegex(ValueError, "unfair grant at 247"):
            score(rows)

    def test_manifest_stimulus(self):
        path = SOURCES[0].with_name("first.jsonl")
        self.assertEqual(stimulus(list(vectors())[:35]), path.read_text())
