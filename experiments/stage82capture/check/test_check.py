"""Check the hardware and interpreter trace readers without a candidate executable."""
import json
from pathlib import Path
import tempfile
import unittest

from . import BASE, SEAL, compare_pins, decode, digest, encode, generate


class Check(unittest.TestCase):
    def test_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(digest(BASE/"seal.json"), SEAL)
            self.assertEqual(generate(root), json.loads((BASE/"seal.json").read_bytes()))
            for mode in ("initial", "modified"):
                records = (root/f"{mode}.jsonl").read_text().splitlines()
                expected = [json.loads(s)["expect"] for s in records]
                text = (root/f"{mode}.txt").read_text()
                self.assertIsNone(compare_pins(expected, text))
                for bad in [text[0:-50], text.replace("0", "x", 1), "0"+text, text+"\n"]:
                    with self.assertRaises(ValueError):
                        compare_pins(expected, bad)
                flip = text.index("\n")-1
                diff = compare_pins(expected, text[:flip]+"1"+text[flip+1:])
                self.assertEqual(diff, dict(event=1, port="total", expected=0, observed=1))

    def test_footer(self):
        step = encode(dict(event=1, after={}))
        footer = encode(dict(status="ok", engine="interpreter", checked=1, events=1))
        self.assertEqual(decode(step+"\n"+footer, 1, 1), [{}])
        for bad in [step, footer, step+"\n"+step, footer+"\n"+footer,
                    step.replace("1", "true")+"\n"+footer]:
            with self.assertRaises(ValueError):
                decode(bad, 1, 1)
