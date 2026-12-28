from copy import deepcopy
import json
from unittest import TestCase

from ..stage79a import ORDERS, PHASES
from ..stage82delivery import read
from . import BASE, EXTRA, HERE, RSS_ORDERS, reference, variants
from .report import summarize


def fixture():
    """Synthetic values with a real topology and monitor. No benchmark execution."""
    info = dict(**reference(), binaries=[BASE, "a"*64], source="b"*64, rust="rustc test")

    def runs(orders, make):
        return {name: [dict(order=o, values={k: {p: make(k) for p in (*phases, "verify", *EXTRA)}
                                            for k in o}) for o in orders] for name, phases in PHASES.items()}

    windows = []
    for i in (1, 2):
        raw = read(HERE.parent/f"stage82cpu/shared/{i}.json.gz")
        host = {k: raw[k] for k in ("preflight", "cpu", "policy", "end_policy", "monitor", "samples")}

        def timing(k):
            ns = 100 if k == "B" else 200
            return dict(wall=ns, cpu_ns=ns, wait=0, cpu=host["cpu"], private_core=True,
                        affinity=[host["cpu"]])

        windows.append(dict(**info, **host, runs=runs(ORDERS, timing)))
    return windows, dict(**info, cpu=12, runs=runs(RSS_ORDERS, lambda _: 100))


class Contracts(TestCase):
    def test_same_size_different_key_order(self):
        data = b'{\n  "options": {"source_comments": true},\n  "format": "id",\n  "top": "Demo"\n}\n'
        changed = dict(variants(data))
        self.assertEqual(json.loads(data), json.loads(changed["reordered"]))
        self.assertEqual(len(data), len(changed["reordered"]))
        self.assertTrue(changed["reordered"].startswith(b'{\n\t"top"'))
        self.assertFalse(json.loads(changed["stale"])["options"]["source_comments"])
        self.assertEqual(changed["duplicate"].count(b'"format"'), 2)

    def test_positive_and_negative_paths_both_matter(self):
        pair, memory = fixture()
        self.assertEqual(summarize(pair, memory)["stop"], [])
        for row in pair[0]["runs"]["n4b"]:
            row["values"]["B"]["duplicate"]["wall"] = 230
        report = summarize(pair, memory)
        self.assertEqual(report["stop"], [["n4b", "duplicate", "wall"]])
        self.assertFalse(report["results"]["n4b"]["duplicate"]["wall"]["repeated_tail"])
        self.assertEqual(report["results"]["n4b"]["delivery"]["wall"]["direction"], "faster")

    def test_peak_and_repeated_tail(self):
        pair, memory = fixture()
        memory["runs"]["r6c"][0]["values"]["B"]["stale"] = 111
        for window in pair:
            window["runs"]["r6c"][0]["values"]["B"]["reordered"]["wall"] = 221
        report = summarize(pair, memory)
        self.assertCountEqual(report["stop"], [["r6c", "stale", "rss"], ["r6c", "reordered", "wall"]])

    def test_incomplete_or_mixed_data(self):
        initial, memory = fixture()
        for field in ("affinity", "cpu", "monitor", "elapsed", "policy", "order", "role", "digest",
                      "input", "control", "rss", "variant"):
            pair, peaks = deepcopy(initial), deepcopy(memory)
            first = pair[0]
            row = first["runs"]["n4b"][0]
            phase = row["values"]["B"]["duplicate"]
            if field == "affinity":
                phase["affinity"] = [12]
            elif field == "cpu":
                phase["cpu_ns"] = 0
            elif field == "monitor":
                first["monitor"] = [10]
            elif field == "elapsed":
                phase["wall"] = 10**18
            elif field == "policy":
                first["end_policy"] = {}
            elif field == "order":
                row["order"] = "BAR"
            elif field == "role":
                del row["values"]["R"]
            elif field == "digest":
                peaks["binaries"] = [BASE, BASE]
            elif field == "input":
                first["cases"]["n4b"]["inputs"] = {}
            elif field == "control":
                del first["cases"]["r6c"]["controls"]["file"]
            elif field == "rss":
                peaks["runs"]["n4b"][0]["values"]["A"]["stale"] = 0
            else:
                peaks["variants"]["n4b"].pop("duplicate")
            with self.subTest(field=field), self.assertRaises(ValueError):
                summarize(pair, peaks)
