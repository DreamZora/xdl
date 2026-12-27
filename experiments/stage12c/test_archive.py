"""Offline consistency checks, independent of the Rust build or EDA tools."""
import json
from pathlib import Path
import unittest

from ..round2.widths.front import CASES
from ..round2.widths.hardware import checksum, ram_source
from ..round3.scaling.execute import files_for
from ..stage8b.storage.oracle import Case
from .front import location

REPORT = json.loads(Path(__file__).with_name("results.json").read_text())
TARGETS = {"sv", "v", "rtlil", "gates"}


class Archive(unittest.TestCase):
    def test_no_implicit_suffix_or_reserved_word_changes(self):
        self.assertFalse(REPORT["quick"])
        self.assertEqual(set(REPORT["compilers"]), {"baseline", "compiler", "candidate", "orc"})
        self.assertEqual(set(REPORT["types"]), {x[0] for x in CASES} | {"stale", "bias", "stride"})
        for key, binding, _, _ in CASES:
            item = REPORT["types"][key]
            self.assertEqual(item["binding"], binding)
            self.assertEqual(location(item["baseline"]), location(item["default"]))
            candidate = item["candidate"]
            if key in ("local", "branches"):
                self.assertEqual(candidate, "uint[8]")
            elif key not in ("untyped", "wrap_context", "condition", "overflow_local", "bad_bit", "nonconstant"):
                self.assertEqual(candidate["code"], "E_SYNTAX")
        self.assertEqual(len(REPORT["reserved"]), 6)
        for entry in REPORT["reserved"].values():
            self.assertEqual(location(entry["baseline"]), location(entry["default"]))
            issue = entry["default"]
            self.assertIn(f"'{issue['token']}_data'", issue["message"])

    def test_width_changes_and_hardware_replays(self):
        for key, width, code, token in [
            ("stale", 5, "E_TYPE", "+%"), ("bias", 4, "E_RANGE", "2048"), ("stride", 2, "E_RANGE", "5")
        ]:
            item = REPORT["types"][key]
            self.assertEqual((item["width"], item["candidate"]["code"], item["candidate"]["token"]),
                             (width, code, token))
        self.assertEqual(set(REPORT["channels"]), {"storage/event", "storage/async_fifo"})
        for outputs in REPORT["channels"].values():
            self.assertEqual(set(outputs), TARGETS | {"ir", "netmap"})
        for style in ("explicit", "typed"):
            results = REPORT[style]
            quant = results["quant"]
            self.assertEqual(quant["samples"], 14192)
            self.assertEqual(quant["nodes"], 84 if style == "explicit" else 82)
            self.assertEqual(set(quant["hardware"]), TARGETS)
            for target, data in quant["hardware"].items():
                self.assertEqual(data["sha256"], quant["outputs"][target])
                self.assertEqual(data["mapped"], 422 if target == "gates" else 720)
            for key, width, flops in [("strip4", 4, 42), ("strip5", 5, 44), ("log", 4, 157)]:
                item = results[key]
                files = files_for(style, width, key == "log")
                self.assertEqual(item["sources"], {k: checksum(v) for k, v in files.items()})
                self.assertEqual(item["samples"], 2807)
                self.assertEqual(set(item["hardware"]), TARGETS)
                for cost in item["hardware"].values():
                    self.assertEqual(cost["mapped_flops"], flops)
                for engine in (("trace",) if key == "log" else ("interpreter", "orc")):
                    self.assertEqual(item[engine], REPORT["explicit"][key][engine])

    def test_ram_retains_exact_unwritten_bit_counterexample(self):
        for style in ("explicit", "typed"):
            ram = REPORT[style]["ram"]
            self.assertEqual(len(ram), 4)
            for width, high, primed in [(8, 128, False), (9, 128, False), (9, 128, True), (9, 384, False)]:
                key = f"W{width}/{high}/primed={primed}"
                item = ram[key]
                source = ram_source(Case("read_old", width, 3), "local" if style == "typed" else "current", high)
                self.assertEqual(item["source"], checksum(source))
                self.assertEqual(item["trace"], REPORT["explicit"]["ram"][key]["trace"])
                self.assertEqual(item["samples"], 117 if primed else 114)
                self.assertEqual(set(item["hardware"]), TARGETS)
                changes = []
                if key == "W9/128/primed=False":
                    changes = [["mapped.v", n, phase, "xxxxxxxxx", "0xxxxxxxx"] for n, phase in
                               [(2, "after"), (3, "before"), (3, "after"), (4, "before")]]
                for cost in item["hardware"].values():
                    self.assertEqual(cost["mapped"]["flops"], 36 if high == 384 else 32)
                    self.assertEqual(cost.get("unwritten_differences", []), changes)
