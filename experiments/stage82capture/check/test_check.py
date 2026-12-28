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


class Archive(unittest.TestCase):
    def test_observations(self):
        from hashlib import sha256
        from . import FORMATS, HERE, SOURCES
        from .faults import changes

        seal = json.loads((BASE/"seal.json").read_bytes())
        for mode in ("initial", "modified"):
            root = BASE/mode
            data = json.loads((HERE/(mode+".json")).read_bytes())
            self.assertIs(data["ok"], True)
            self.assertEqual(data["seal"], SEAL)
            self.assertEqual(data["mode"], mode)
            self.assertEqual(data["events"], seal["events"])
            self.assertEqual(data["compiler"], "f80900b27a85405414ee22946a18decbda7a644a520cfee40e2d9e0486516096")
            runs = data["runs"]
            for name in SOURCES:
                self.assertEqual(data["sources"][name]["sha256"], digest(root/name))
                self.assertEqual(data["mapping"]["sources"][name], digest(root/name))
            for fmt in FORMATS:
                self.assertEqual(runs[fmt]["stdout"], data["mapping"]["outputs"][fmt]["sha256"])
                self.assertEqual(runs[fmt]["stdout"], runs["recovered-"+fmt]["stdout"])
                hw = data["hardware"][fmt]
                self.assertEqual(hw["events"], seal["events"])
                self.assertEqual(hw["cells"], sum(hw["types"].values()))
                self.assertEqual(hw["registers"], dict(sample_clk=72, log_clk=31))
                for suffix in ("raw", "mapped"):
                    self.assertEqual(runs[f"{fmt}-{suffix}-run"]["stdout"], seal["files"][mode+".txt"])
            self.assertEqual(runs["netmap"]["stdout"], data["mapping"]["netmap"])
            self.assertEqual(runs["netmap"]["stdout"], runs["recovered-netmap"]["stdout"])
            self.assertEqual(set(data["faults"]), changes(mode).keys())
            expected_errors = {"implicit": "E_TARGET", "stale": "E_STALE_RTL"}
            for name, (file, old, new) in changes(mode).items():
                diff = seal[mode]["faults"][name]
                mutant = (root/file).read_bytes().replace(old.encode(), new.encode())
                self.assertEqual(data["faults"][name], dict(first=diff, mutated=sha256(mutant).hexdigest(), file=file))
                self.assertEqual(runs[name+"-restored"]["stdout"], runs["replay"]["stdout"])
                self.assertEqual(runs[name+"-v-run"]["stdout"], runs[name+"-sv-run"]["stdout"])
                self.assertNotEqual(runs[name+"-v-run"]["stdout"], seal["files"][mode+".txt"])
                expected_errors[name+"-stop"] = (
                    "E_MISMATCH: event {event} signal={port} expected={expected} actual={observed} ".format(**diff))
            for key, status in runs.items():
                self.assertGreater(status["ns"], 0)
                self.assertGreater(status["peak_kib"], 0)
                self.assertEqual(status["rc"], int(key in expected_errors))
                text = status.get("diagnostic", "")
                self.assertEqual(status["stderr"], sha256(text.encode()).hexdigest())
                if key in expected_errors:
                    self.assertIn(expected_errors[key], text)
                else:
                    self.assertEqual(text, "")
