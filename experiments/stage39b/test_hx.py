"""Offline checks do not require the FPGA tools or compiler."""
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import paths
from .flow import pinout
from .shared import DEPTHS, HERE, VARIANTS, check, prepare, samples, word

ARCHIVE = json.loads((HERE/"results.json").read_bytes())


def expected(depth):
    rows = []
    for step, (_,_,before,after) in enumerate(samples(depth), 1):
        for phase, state in (("P", before), ("S", after)):
            if state:
                rows.append(f"{step} {phase} {state['q']:016b} {state['delayed']:016b}")
    return "\n".join(rows+[f"END {step}",""])


class Circuit(unittest.TestCase):
    def test_collision_then_stopped_reader(self):
        tx = list(samples(8))
        self.assertEqual(tx[1][3], dict(q=word(0), delayed=0))
        self.assertEqual(tx[12][3]["q"], word(4) ^ 65535)
        self.assertEqual(tx[13][3], dict(q=word(4) ^ 65535, delayed=word(4) ^ 65535))
        self.assertEqual(tx[14][3]["q"], word(4) ^ 0x8135)
        self.assertEqual(tx[-2][3]["q"], word(0) ^ 0x8135)
        self.assertEqual(tx[-1][3]["delayed"], tx[-2][3]["q"])

    def test_wrong_lane_unknown_and_missing_output(self):
        trace = expected(8)
        check(trace, 8)
        for field in (2, 3):
            rows = trace.splitlines()
            row = rows[3].split()
            row[field] = "x"*16
            rows[3] = " ".join(row)
            with self.assertRaisesRegex(ValueError, "3 P"):
                check("\n".join(rows), 8)
        with self.assertRaises(ValueError):
            check(trace.split("END")[0], 8)

    def test_mutants(self):
        for depth in DEPTHS:
            faults = ARCHIVE["faults"][str(depth)]
            self.assertIn("sample 2 phase=after signal=delayed expected=0 actual=23185", faults["early"])
            self.assertIn(f"sample {depth+5} phase=after signal=q", faults["old"])

    def test_inputs_and_trace(self):
        cases = ARCHIVE["cases"]
        self.assertEqual(set(cases), {f"{d}_{v}" for d in DEPTHS for v in VARIANTS})
        with TemporaryDirectory() as temp:
            work = Path(temp)
            for d in DEPTHS:
                oracle = check(expected(d), d)
                for variant in VARIANTS:
                    row = cases[f"{d}_{variant}"]
                    self.assertEqual(row["trace"], oracle)
                    prepare(work, d, variant == "manual_sv")
                    pinout(work, d)
                    for file in ("Ram.xum","bench.sv","pins.pcf","data.hex","checks.jsonl","stimulus.txt"):
                        self.assertEqual(row["sha256"][file], sha256((work/file).read_bytes()).hexdigest())


class Implementation(unittest.TestCase):
    def test_archives_and_failed_routes(self):
        hashes = set()
        for name, case in ARCHIVE["cases"].items():
            depth, variant = name.split("_", 1)
            bits = HERE/"bits"/f"{name}.bin.gz"
            if variant.startswith("default") and depth != "8":
                self.assertEqual(case["placement"], "failed")
                self.assertGreater(case["LC"], 1280)
                self.assertNotIn("chip", case)
                self.assertNotIn("paths", case)
                self.assertFalse(bits.exists())
                continue
            self.assertEqual(case["placement"], "routed")
            raw = gzip.decompress(bits.read_bytes())
            digest = sha256(raw).hexdigest()
            hashes.add(digest)
            self.assertEqual(len(raw), 32220)
            self.assertEqual(case["chip"]["sha256"], digest)
            self.assertEqual(case["chip"]["trace"], case["trace"])
            self.assertEqual(case["internal"], case["trace"])
            self.assertIn("xxxxxxxxxxxxxxxx", case["raw_io"]["first"])
        self.assertEqual(len(hashes), 11)

    def test_read_paths(self):
        for name, case in ARCHIVE["cases"].items():
            if "paths" not in case:
                continue
            p = case["paths"]
            d, variant = name.split("_", 1)
            n = 0 if variant.startswith("default") else (2 if d == "512" else 1)
            self.assertEqual(len(p["blocks"]), n)
            self.assertEqual(case["mapped"].get("SB_RAM40_4K", 0), n)
            self.assertEqual(case["physical"].get("ICESTORM_RAM", 0), n)
            self.assertEqual(len(p["q_wire_setup_ps"]), 16)
            self.assertEqual(len(p["launch_sink_ps"]), 16)
            self.assertEqual(len(p["ram_sink_ps"]), 16 if n else 0)
            self.assertEqual(p["feedback"], list(range(16)) if variant == "forward_il" else [])
            for tile in p["blocks"].values():
                self.assertEqual(tile, dict(read=int(d == "512"), write=0, specified=int(d)*16//n))
            peak = p["peak"]
            self.assertEqual(peak["setup_ps"] + peak["tco_ps"] + sum(x for _,x in peak["arcs"]),
                             max(p["launch_sink_ps"]))
            self.assertEqual(p["ends_at_sink"], n != 0)
            self.assertEqual(max(p["launch_sink_ps"]) == p["period_ps"], p["ends_at_sink"])

    def test_sdf_units_corners_duplicates(self):
        header = "(TIMESCALE 1ps)\n(DIVIDER /)\n"
        wire = "(INTERCONNECT a/O b/I0 (11:11:11) (11:11:11))\n"
        self.assertEqual(paths.parse(header+wire)[0], {"b/I0": ("a/O",11)})
        for bad in (header.replace("ps","ns")+wire, header+wire*2, header+wire.replace(":11:",":10:")):
            with self.assertRaises(ValueError):
                paths.parse(bad)
