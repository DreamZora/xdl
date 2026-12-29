"""Verify ternary enumeration independently with whole-word completions."""

from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ...stage78lang.replay import digest, fingerprint
from . import DEFAULT, HERE, WIDTHS, expected, words
from .clients import CLIENTS, circuit
from .replay import FORMATS
from . import latency


def possibilities(word):
    for bits in product(*["01" if b == "x" else b for b in word]):
        yield int("".join(bits), 2)


def consensus(values):
    return "".join(bit[0] if len(set(bit)) == 1 else "x" for bit in zip(*values, strict=True))


class MaskTests(TestCase):
    def test_all_two_bit_completions(self):
        cases = list(words(2))
        self.assertEqual(len(set(cases)), 3**6)
        for args in cases:
            results = set()
            for a, b, m in product(*map(possibilities, args)):
                out = (a & ~m) | (b & m)
                results.add(f"{out:02b}{int(out != a)}")
            got = expected(*args)
            self.assertEqual(got["merged"] + got["changed"], consensus(results), args)

    def test_selected_prior_and_changed_are_separate(self):
        self.assertEqual(expected("x", "1", "1"), dict(merged="1", changed="x"))
        self.assertEqual(expected("1", "1", "x"), dict(merged="1", changed="0"))
        self.assertEqual(expected("0x", "11", "11"), dict(merged="11", changed="1"))
        self.assertEqual(expected("1x", "x0", "00"), dict(merged="1x", changed="0"))


class RecordedTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((HERE / "results.json").read_text())

    def test_modules_and_diagnostics(self):
        self.assertEqual(self.record["modules"], {
            name: digest(root / "std/XMaskMerge.xdl") for name, root in
            (("frozen", DEFAULT), ("tree", HERE / "optimization"))})
        self.assertEqual(self.record["diagnostics"], dict(zero=["E_PARAM", 3, 13],
                         width=["E_TYPE", 7, 86], unbound=["E_IMPORT", 1, 8]))
        self.assertEqual(self.record["formats"], list(FORMATS))

    def test_widths_and_costs(self):
        cases = self.record["cases"]
        self.assertEqual(set(cases), set(map(str, WIDTHS)))
        self.assertEqual(sum(s["count"] for s in cases.values()), 28184)
        self.assertEqual(sum(s["unknown"] for s in cases.values()), 24242)
        for key, measured in cases.items():
            w = int(key)
            rows = [(ins, expected(*ins)) for ins in words(w)]
            self.assertEqual(measured["fingerprint"], fingerprint(rows))
            self.assertEqual(measured["changed"], Counter(out["changed"] for _, out in rows))
            self.assertEqual(measured["count"], len(rows))
            self.assertEqual(measured["notice"], w not in (8, 32))
            self.assertEqual(measured["unknown"], sum("x" in "".join(ins) for ins, _ in rows))
            for fmt in FORMATS:
                old, new = (measured[n]["costs"][fmt] for n in ("frozen", "tree"))
                self.assertEqual(old["combinational"], 8*w - 1)
                self.assertEqual(new["combinational"], (4 if w <= 64 else 8)*w - 1)
                self.assertEqual((old["flops"], new["flops"]), (0, 0))
                self.assertLessEqual(new["depth"], old["depth"])
                self.assertEqual(new["lut_depth"], old["lut_depth"])
                self.assertEqual(measured["tree"]["lut_x_loss"][fmt],
                                 measured["frozen"]["lut_x_loss"][fmt])
        for fmt in FORMATS:
            for pin, total in (("merged", 14388), ("changed", 9210)):
                self.assertEqual(sum(c["tree"]["lut_x_loss"][fmt][pin] for c in cases.values()), total)

    def test_caller_inputs_sources_and_first_faults(self):
        faults = dict(ApbGpio="6 phase=after signal=gpio_out expected=84 actual=340",
                      ProductView="50 phase=after signal=updated expected=0 actual=64",
                      MaskedPick="1 phase=after signal=changed expected=0 actual=1")
        self.assertEqual(set(self.record["clients"]), set(CLIENTS))
        for top, (vectors, _, _) in CLIENTS.items():
            item = self.record["clients"][top]
            rows = list(vectors())
            self.assertEqual(item["samples"], len(rows))
            self.assertEqual(item["observations"], sum(1 + ("before" in r) for r in rows))
            self.assertEqual(item["vectors"], fingerprint(rows))
            self.assertEqual(item["fault"]["first"], "E_MISMATCH: sample " + faults[top])
            with TemporaryDirectory() as tmp:
                for mode in ("explicit", "frozen", "tree", "fault"):
                    _, source = circuit(Path(tmp), top, mode != "explicit", mode == "fault")
                    self.assertEqual(item[mode]["source"], source)
            for fmt in FORMATS:
                base = item["explicit"]["costs"][fmt]
                tree = item["tree"]["costs"][fmt]
                self.assertEqual(tree["flops"], 32 if top == "ApbGpio" else 0)
                self.assertLessEqual(tree["combinational"], base["combinational"])
                self.assertEqual(tree["depth"], base["depth"])
                self.assertEqual(tree["lut_depth"], base["lut_depth"])

    def test_latency_observes_same_trajectory(self):
        report = json.loads(latency.REPORT.read_text())
        repeat = json.loads((HERE / "repeat.json").read_text())
        for field in ("compiler", "affinity", "samples"):
            self.assertEqual(report[field], repeat[field])
        for w in latency.WIDTHS:
            case = report["cases"][str(w)]
            input_text = "".join(json.dumps(row)+"\n" for row in latency.vectors(w))
            self.assertEqual(case["input"], sha256(input_text.encode()).hexdigest())
            other = repeat["cases"][str(w)]
            self.assertEqual(other["input"], case["input"])
            self.assertEqual(len(set(case["sim"]["sha256"].values())), 1)
            for op in ("sim", "sv"):
                self.assertEqual(other[op]["sha256"], case[op]["sha256"])
                for row in (case[op], other[op]):
                    self.assertEqual(len(row["pairs_ns"]), latency.PAIRS)
                    self.assertTrue(all(a > 0 and b > 0 for a, b in row["pairs_ns"]))
