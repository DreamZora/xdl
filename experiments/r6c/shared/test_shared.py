"""Check the stimulus and archive offline, without invoking Xumi or EDA tools."""
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from ...stage6a.oracle import vectors_text
from . import BASE, DEBUG, SIZE
from .__main__ import FAULTS, SOURCE, TARGETS, coverage, isolation
from .oracle import IMAGE, rows


class Shared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.trace = list(rows())

    def test_first_tie(self):
        # Both masters present a read and a write to the same word in slot 2.
        self.assertEqual([(b["grant_dma"], b["grant_write"]) for _, _, b in self.trace[2:6]],
                         [(0, 0), (1, 0), (0, 1), (1, 1)])
        for _, _, b in self.trace[6:11]:
            for master in ("c", "d"):
                self.assertEqual(b[master+"_rdata"], 0x70513213)
                self.assertEqual(b[master+"_bvalid"], 1)
        self.assertEqual(self.trace[12][2]["rd_data"], 0xde34be78)

    def test_round_robin(self):
        next_master = 0
        wins = [0, 0]
        for pins, _, b in self.trace:
            if pins["rst"]:
                next_master = 0
                continue
            self.assertEqual(b["grant"], b["c_req"] or b["d_req"])
            if b["c_req"] and b["d_req"]:
                self.assertEqual(b["grant_dma"], next_master)
                wins[next_master] += 1
            if b["grant"]:
                next_master = 1-b["grant_dma"]
        self.assertEqual(wins, [28, 16])

    def test_hold(self):
        for master in ("c", "d"):
            for channel in ("aw", "w", "ar", "r", "b"):
                key = master+"_"+channel
                prior = None
                for p, _, b in self.trace:
                    if p["rst"]:
                        prior = None
                        continue
                    source, sink = (p, b) if channel in ("aw", "w", "ar") else (b, p)
                    beat = {k: v for k, v in source.items() if k.startswith(key) and k not in DEBUG}
                    if prior:
                        self.assertEqual(beat, prior)
                    prior = beat if source[key+"valid"] and not sink[key+"ready"] else None

    def test_scan_from_physical_events(self):
        image = bytearray(IMAGE)
        reads = writes = noops = errors = 0
        for p, _, b in self.trace:
            if p["rst"] or not b["grant"]:
                continue
            addr = b["grant_addr"]-BASE
            if b["grant_error"]:
                self.assertFalse(b["wr_fire"] or b["rd_fire"])
                errors += 1
            elif b["rd_fire"]:
                self.assertFalse(b["wr_fire"])
                self.assertEqual(b["rd_data"], int.from_bytes(image[addr:addr+4], "little"))
                reads += 1
            elif b["wr_fire"]:
                self.assertIn(addr, range(0, SIZE, 4))
                for i in range(4):
                    if b["wr_strb"] >> i & 1:
                        image[addr+i] = b["wr_data"] >> (8*i) & 255
                writes += 1
            else:
                self.assertTrue(b["grant_write"])
                noops += 1
        self.assertEqual((reads, writes, noops, errors), (46, 45, 2, 10))
        self.assertEqual(image[512:524], bytes.fromhex("fe ca 00 00 98 ba dc") + IMAGE[519:520]
                         + bytes.fromhex("ef be ad de"))
        self.assertEqual(image[768:772], bytes.fromhex("ea 1d ad ab"))
        self.assertEqual(image[772:776], IMAGE[772:776])
        self.assertEqual(image[-16:], IMAGE[-16:])
        scanned = b"".join(a["probe"].to_bytes(4, "little") for p, a, _ in self.trace if p["scan"])
        self.assertEqual(scanned, image)

    def test_error_and_reset(self):
        replies = [b["d_bresp"] for p, _, b in self.trace
                   if p["inject"] and b["d_bvalid"] and p["d_bready"]]
        self.assertEqual(replies, [2, 0])
        p, a, b = self.trace[190]
        self.assertEqual((p["rst"], b["wr_fire"], b["c_rvalid"]), (1, 1, 1))
        self.assertEqual((a["grant"], a["d_bvalid"], a["c_rvalid"]), (0, 0, 0))

    def test_isolation_rejects_alias(self):
        module = dict(cells={}, ports={"c_awvalid": dict(bits=[9]), "d_arready": dict(bits=[9])})
        for name in self.trace[0][0] | self.trace[0][1]:
            module["ports"].setdefault(name, dict(bits=[]))
        with self.assertRaisesRegex(ValueError, "combinational"):
            isolation(module)

    def test_archive(self):
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        encoded = vectors_text(SimpleNamespace(vectors=self.trace)).encode()
        self.assertEqual(report["vectors_sha256"], sha256(encoded).hexdigest())
        self.assertEqual(report["source_sha256"], sha256(SOURCE.read_bytes()).hexdigest())
        self.assertEqual(report["image_sha256"], sha256(IMAGE).hexdigest())
        self.assertEqual(report["coverage"], coverage(self.trace))
        self.assertEqual(report["orc"], "E_TARGET")
        self.assertEqual(set(report["faults"]), set(FAULTS))
        for name, (_, _, n, pin, want, got) in FAULTS.items():
            self.assertEqual(self.trace[n-1][1][pin], want)
            self.assertNotEqual(want, got)
            self.assertEqual(report["faults"][name]["first_difference"], [n, "after", pin, want, got])
        self.assertEqual(set(report["hardware"]), set(TARGETS))
        for name, hw in report["hardware"].items():
            self.assertEqual(hw["raw"]["initial_sha256"], report["image_sha256"])
            self.assertEqual(hw["isolation"], dict(input_bits=245, output_bits=85, request_bits=2, paths=0))
            self.assertGreaterEqual(hw["mapped"]["flops"], SIZE*8)
            if name == "gates":
                self.assertEqual(hw["raw"]["data_flops"], SIZE*8)
            else:
                self.assertEqual((hw["raw"]["reads"], hw["raw"]["writes"]), (1, 1))
