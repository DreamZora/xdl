"""Offline checks for memory coverage, pointer alignment, costs and both CPU variants."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

from .. import firmware as fw
from ..arbiter.test_audit import fixture
from .report import check_record, differences, scan, shape


def probe(profile):
    body, final = fixture(profile)
    rom = fw.image(profile)
    rows = list(body)
    for n in range(256):
        addr = slice(n*4, n*4+4)
        view = dict(probe_ram=int.from_bytes(final[addr], "little"),
                    probe_rom=int.from_bytes(rom[addr], "little"))
        rows.append((dict(rst=1, scan=1, scan_addr=n), view, view.copy()))
    return SimpleNamespace(rows=rows, samples=len(body))


def record():
    raw = shape({"DmaSoc": {}}, "quiet", "sv")
    logic = dict(combinational=7, depth=3, metadata=1,
                 path=dict(start="x", end="y", gates={"$_AND_": 3}),
                 kinds={"$_AND_": 7, "$_DFF_P_": 8200, "$scopeinfo": 1})
    return dict(raw=raw, logic=logic, bytes=77, sha256="00"*32, mapped=dict(cells=8207, flops=8200))


class Coverage(unittest.TestCase):
    def test_all_profiles_and_scan(self):
        for profile in fw.PROFILES:
            case = probe(profile)
            self.assertEqual(scan(case, profile)["scratch"], int(profile == "race"))
        case.rows.pop()
        with self.assertRaisesRegex(ValueError, "scan"):
            scan(case, profile)

    def test_skip_or_duplicate_and_wrong_edge(self):
        case = probe("race")
        case.rows[-1][0]["scan_addr"] = 254
        with self.assertRaisesRegex(ValueError, "address"):
            scan(case, "race")
        case.rows[-1][0]["scan_addr"] = 255
        case.rows[-1][1]["probe_ram"] ^= 1
        with self.assertRaisesRegex(ValueError, "drift"):
            scan(case, "race")

    def test_bad_tail_guard_and_exit(self):
        for addr, bit in ((0x2fc, 31), (0x300, 0), (0x3fc, 0)):
            case = probe("quiet")
            for view in case.rows[case.samples + addr//4][1:]:
                view["probe_ram"] ^= 1 << bit
            with self.assertRaisesRegex(ValueError, "wrong final RAM"):
                scan(case, "quiet")

    def test_wrong_structure_or_gate_counts(self):
        good = record()
        check_record({"DmaSoc": {}}, "quiet", "sv", good)
        for key, field in (("logic", "depth"), ("mapped", "flops"), ("raw", "children")):
            bad = deepcopy(good)
            bad[key][field] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_record({"DmaSoc": {}}, "quiet", "sv", bad)

    def test_one_core_cannot_impersonate_the_other(self):
        old, pipe = record(), record()
        boards = {"old/quiet": {"sv": old}, "pipe/quiet": {"sv": pipe}}
        with self.assertRaisesRegex(ValueError, "stale core"):
            differences(boards)
        pipe.update(sha256="01"*32)
        pipe["logic"]["depth"] += 1
        self.assertEqual(differences(boards)["quiet"]["sv"]["depth"], 1)
