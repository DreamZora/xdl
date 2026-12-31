"""Check the archived observations, control predicates and fixture without EDA tools."""
from hashlib import sha256
from itertools import product
import json
import unittest
from unittest.mock import patch

from xumi_tools.project import digest, resolve
from . import HERE, PROJECT, events, image, palette, trace
from .audit import compare, expected_trace, verify_enable


class Palette(unittest.TestCase):
    def test_fixture_and_archive(self):
        resolve(PROJECT/"xumi.toml").verify_lock()
        self.assertEqual((PROJECT/"preview.jsonl").read_text(), trace(list(events())[:24]))
        self.assertEqual((PROJECT/"table/colors.hex").read_text(), image())
        archive = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(archive["tools"]["bench.sv"], digest(HERE/"bench.sv"))
        self.assertEqual(archive["base"]["lock"], digest(PROJECT/"xumi.lock"))
        self.assertEqual(archive["inverted"]["failures"], ["E_LOCK", "E_MISMATCH"])
        self.assertNotEqual(archive["base"]["lock"], archive["inverted"]["lock"])
        for alt, key in enumerate(("base", "inverted")):
            record = archive[key]
            rows = list(events(alt))
            self.assertEqual(record["events"], len(rows))
            self.assertEqual(record["image"], sha256(image(alt).encode()).hexdigest())
            self.assertEqual(record["trace"], sha256(trace(rows).encode()).hexdigest())
            self.assertEqual(set(record["formats"]), {"sv", "v", "rtlil", "gates"})
            for fmt, item in record["formats"].items():
                self.assertEqual([int(v, 16) for v in item["recovered"]], palette(alt))
                for mapped, field in enumerate(("source_trace", "mapped_trace")):
                    text = "\n".join(expected_trace(rows, mapped))+"\n"
                    self.assertEqual(sha256(text.encode()).hexdigest(), item[field])
                cells = item["cells"]
                self.assertEqual(cells.get("TRELLIS_DPR16X4", 0), 0 if fmt == "gates" else 3)
                self.assertEqual(cells["TRELLIS_FF"], 205 if fmt == "gates" else 13)

    def test_old_word_and_masks(self):
        rows = list(events())
        self.assertEqual(rows[83]["expect"], dict(rgb=0x149, valid=1, preview=0x145))
        seen = set()
        for low, high in zip(rows[50:306:2], rows[51:306:2], strict=True):
            controls = high["inputs"]
            self.assertEqual(controls["index"], controls["entry"])
            seen.add((controls["channels"], controls["entry"]))
            mask = sum(15 << (4*i) for i in range(3) if controls["channels"] & 1 << i)
            old = low["expect"]["preview"]
            self.assertEqual(high["expect"]["rgb"], old)
            self.assertEqual(high["expect"]["preview"], (old & ~mask) | (controls["color"] & mask))
        self.assertEqual(seen, set(product(range(8), range(16))))

    def test_reset_suppresses_writes_but_retains_edits(self):
        for alt in (False, True):
            rows = list(events(alt))
            self.assertEqual(len(rows), 434)
            self.assertEqual(rows[307]["expect"]["valid"], 0)
            self.assertEqual(rows[307]["expect"]["rgb"], rows[305]["expect"]["rgb"])
            for i in range(16):
                old = rows[339+2*i]["expect"]["preview"]
                self.assertNotEqual(old, palette(alt)[i])
                self.assertEqual(rows[371+2*i]["expect"], dict(valid=0, rgb=0, preview=old))
                self.assertEqual(rows[403+2*i]["expect"], dict(valid=1, rgb=old, preview=old))

    def test_damage_changes_only_one_initial_word(self):
        report = json.loads((HERE/"results.json").read_bytes())
        for alt, key in enumerate(("base", "inverted")):
            rows = list(events(alt))
            fault = report[key]["formats"]["sv"]["fault"]
            broken = palette(alt)
            broken[11] ^= 1 << 6
            # Replay the corruption from power-up until the first green write.
            with patch("experiments.stage36b.palette", return_value=broken):
                wrong = expected_trace(events(alt), True)
            text = "\n".join(wrong)+"\n"
            differences = compare(text, rows, True)
            self.assertEqual(differences[0], fault["first"])
            self.assertEqual([d["event"] for d in differences],
                             [12, 41, 42, 43, 73, 74, 75, 105, 106, 107, 137, 138, 139])
            self.assertEqual(fault["count"], len(differences))
            self.assertEqual(sha256(text.encode()).hexdigest(), fault["sha256"])

    def test_unknown_before_first_rising_edge(self):
        rows = list(events())
        before, mapped = (expected_trace(rows, x) for x in (False, True))
        self.assertEqual(sum(a != b for a, b in zip(before, mapped)), 17)
        self.assertEqual(before[17:], mapped[17:])
        self.assertEqual(before[0], "149 x xxx")
        self.assertEqual(mapped[0], "149 0 000")
        with self.assertRaisesRegex(ValueError, "length"):
            compare("\n".join(mapped[:-1]), rows, True)

    def test_reset_lut_fault(self):
        ports = dict(edit=[4], rst=[5], channels=[6, 7, 8])
        lut = dict(connections=dict(A=["0"], B=[6], C=[4], D=[5]), parameters=dict(INIT="0000000011000000"))
        verify_enable({10: lut}, ports, 10, 0)
        lut["parameters"]["INIT"] = "1100000011000000"
        with self.assertRaisesRegex(ValueError, "write enable"):
            verify_enable({10: lut}, ports, 10, 0)
