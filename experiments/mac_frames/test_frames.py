"""Independent packet facts and the checked-in multi-output evidence."""
from hashlib import sha256
from itertools import islice
import json
from pathlib import Path
import unittest
from zlib import crc32

from .oracle import A, FAULTS, PLANS, packet, rows, schedule, transactions, valid


class Frames(unittest.TestCase):
    def test_fcs_order_and_overflow(self):
        self.assertEqual(crc32(b"123456789"), 0xcbf43926)
        self.assertEqual(packet(A)[-4:], bytes.fromhex("ea2a8cf8"))
        self.assertEqual(crc32(packet(A)[8:]), 0x2144df1c)
        long = next(p.rx for p in PLANS if p.name == "wrapped_length")
        self.assertEqual(len(long), 72 + 128)
        self.assertEqual(crc32(long[8:]), 0x2144df1c)
        self.assertFalse(valid(long, ()))

    def test_minimum_gap_and_recovery(self):
        stream = [o for _, o in schedule()]
        self.assertEqual(bytes(x["tx_data"] for x in stream[1:73]), packet(A))
        self.assertFalse(any(x["tx_en"] for x in stream[73:85]))
        self.assertEqual((stream[83]["tx_ready"], stream[84]["tx_ready"], stream[85]["tx_en"]), (0, 1, 1))
        self.assertEqual([stream[n-1]["rx_good"] for n in (74, 158, 242)], [1, 0, 1])
        self.assertEqual(transactions(stream), dict(sent=15, accepted=5, discarded=10, canceled=2,
                                                   tx_bytes=1185, tentative=943))
        stream[70]["tx_data"] ^= 1
        with self.assertRaisesRegex(ValueError, "broadcast"):
            transactions(stream)

    def test_archive(self):
        from experiments.example_history import ROOT as HISTORY

        here = Path(__file__).parent
        report = json.loads((here/"results.json").read_text())
        self.assertEqual(report["cycles"], 1496)
        self.assertEqual(report["corpus"], sha256(json.dumps(list(rows()), sort_keys=True).encode()).hexdigest())
        self.assertEqual(set(report["runs"]), {"reference", *FAULTS})
        for mode, data in report["runs"].items():
            wanted = None if mode == "reference" else list(FAULTS[mode][-1])
            self.assertEqual(data["first_difference"], wanted)
            for name, digest in data["inputs"].items():
                text = (HISTORY/"examples/mac_frames"/name).read_text()
                if mode in FAULTS and name == "MacFrames.xdl":
                    old, new, _ = FAULTS[mode]
                    self.assertEqual(text.count(old), 1)
                    self.assertEqual(data["line"], text[:text.index(old)].count("\n")+1)
                    text = text.replace(old, new)
                self.assertEqual(sha256(text.encode()).hexdigest(), digest)
            self.assertEqual(set(data["hardware"]), {"sv", "v", "rtlil", "gates"})
            for hw in data["hardware"].values():
                self.assertEqual(hw["raw_bits"], dict(CrcByte=0, MacFrames=99))
                for k in ("original_first", "mapped_first"):
                    self.assertEqual(hw[k], wanted)

    def test_example_vectors(self):
        example = Path(__file__).resolve().parents[2]/"examples/mac_frames"
        residue = 0
        digits = map(json.loads, (example/"digits.jsonl").read_text().splitlines())
        for vector, digit in zip(digits, b"123456789", strict=True):
            self.assertEqual(vector["inputs"], dict(crc_in=residue ^ 0xffffffff, octet=digit))
            residue = crc32(bytes([digit]), residue)
            self.assertEqual(vector["expect"], dict(result=residue ^ 0xffffffff))

        odd = list(map(json.loads, (example/"body61.jsonl").read_text().splitlines()))
        body = bytes(row["inputs"]["body"] for row in odd[9:70])
        self.assertEqual(bytes(row["expect"]["tx_data"] for row in odd[1:74]), packet(body))
        self.assertEqual(bytes(row["inputs"]["rx_data"] for row in odd[1:74]), packet(body))
        self.assertEqual(odd[74]["expect"]["rx_good"], 1)

        vectors = list(map(json.loads, (example/"short.jsonl").read_text().splitlines()))
        self.assertEqual(len(vectors), 158)
        previous = None
        for vector, (pins, expected) in zip(vectors, islice(schedule(), 158), strict=True):
            self.assertEqual(vector["inputs"], pins)
            self.assertEqual(vector["expect"], expected)
            if "before" in vector:
                self.assertEqual(vector["before"], previous)
            previous = expected
