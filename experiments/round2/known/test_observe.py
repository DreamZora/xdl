import json
import unittest

from .observe import observe, references


def encode(*pins):
    rows = [dict(event=i, after=dict(q=q)) for i, q in enumerate(pins, 1)]
    rows.append(dict(engine="interpreter", events=len(pins), status="ok", checked=0))
    return b"\n".join(json.dumps(row).encode() for row in rows)


class ObservationTests(unittest.TestCase):
    def setUp(self):
        self.widths = dict(q=8)
        self.word = dict(value=5, known=85)
        self.ref = references([dict(before=None, after=dict(q=self.word))], self.widths)

    def test_partial_mismatch_hidden_by_null(self):
        self.assertIsNone(observe(encode(None, None), self.ref, self.widths, False))
        changed = dict(value=0x12, known=0x53)
        diff = observe(encode(self.word, changed), self.ref, self.widths, True)
        self.assertEqual(diff, dict(event=2, sample=1, phase="after", pin="q",
                                    expected=self.word, actual=changed, lost=4, gained=2,
                                    changed=0x11))

    def test_missing_and_false_zero(self):
        self.assertEqual(observe(encode(None, 0), self.ref, self.widths, False)["actual"], 0)
        with self.assertRaises(ValueError):
            references([dict(before=None, after=None)], self.widths)
        with self.assertRaises(ValueError):
            references([dict(before=None, after={})], self.widths)

    def test_invalid_word_even_outside_scored_prefix(self):
        for bad in (dict(value=2, known=1), dict(value=1, known=2), dict(value=True, known=3),
                    dict(value=1, known=256), dict(value=0, known=0, extra=1), None):
            with self.assertRaises(ValueError):
                observe(encode(bad, self.word), self.ref, self.widths, True)

    def test_broken_tail_does_not_count_as_detection(self):
        ref = [self.ref[1]] * 2
        raw = encode(0, None)
        for bad in (raw.splitlines()[0], raw.replace(b'"event": 2', b'"event": 1'),
                    raw.replace(b'"status": "ok"', b'"status": "fail"'),
                    raw.replace(b'"q": null', b'"q": null, "q": null'),
                    raw.replace(b'"q": null', b'"q": false')):
            with self.assertRaises(ValueError):
                observe(bad, ref, self.widths, False)
