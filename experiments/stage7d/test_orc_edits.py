"""Negative controls for paired project edit archives, without a local LLVM."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import orc_edits as m


def fixture():
    rows = [",".join(m.FIELDS)]
    warm = dict(initial="4,0,true,false", unchanged="0,4,false,true", parameter="3,1,true,false",
                comment="3,1,true,false", leaf="3,1,true,false", other="2,2,true,false",
                timing="0,4,true,true", error="", repair="0,4,false,true")
    order = ["cold", "warm"]
    for r in range(1, 11):
        for edit, state in warm.items():
            for mode in order:
                cache = state if mode == "warm" else "4,0,true,false"
                result = ("E_NAME,,,,,0,11,0,0,0,0,0,11" if edit == "error" else
                          f"ok,{cache},128,10,10,10,10,10,10,60")
                rows.append(f"{r},{edit},{order[0]},{mode},{result}")
            order.reverse()
    return ("\n".join(rows) + "\n").encode()


class OrcEditArchive(unittest.TestCase):
    def test_invalid_order_state_and_accounting_report_the_first_bad_pair(self):
        data = fixture()
        for before, after, where in [
            (b"1,initial,cold,cold", b"1,initial,warm,cold", "1 initial cold: first"),
            (b"2,initial,warm,warm", b"2,initial,warm,cold", "2 initial warm: mode"),
            (b"3,1,true,false", b"2,2,true,false", "1 parameter warm: rebuilt"),
            (b"0,4,true,true", b"0,4,false,true", "1 timing warm: timing_rebound"),
            (b"0,4,false,true", b"0,4,false,false", "1 unchanged warm: plan_reused"),
            (b"128,10", b"127,10", "1 initial cold: samples"),
            (b"10,60\n", b"10,61\n", "1 initial cold: total_ns"),
            (b"E_NAME,", b"ok,", "1 error warm: outcome"),
            (b"E_NAME,,,,,", b"E_NAME,0,,,,", "1 error warm: rebuilt"),
            (b"11,0,0,0,0,0,11", b"11,0,0,0,1,0,12", "1 error warm: invalid replay_ns"),
        ]:
            with self.subTest(field=where), self.assertRaisesRegex(ValueError, where):
                m.validate(data.replace(before, after), 10)
        for bad in [data.split(b"10,repair,")[0], data + b"\n", data.replace(b"mode", b"first")]:
            with self.assertRaises(ValueError):
                m.validate(bad, 10)

    def test_round_trip_needs_no_binary_and_rejects_modified_archives(self):
        with TemporaryDirectory() as tmp:
            probe, path = Path(tmp) / "probe", Path(tmp) / "edits.csv"
            probe.write_bytes(b"test probe")
            with patch.object(m.subprocess, "run", return_value=CompletedProcess([], 0, fixture(), b"")):
                m.measure(path, probe, 10)
            probe.unlink()
            with redirect_stdout(StringIO()) as output:
                groups = m.summary(path)
            self.assertEqual(len(output.getvalue().splitlines()), 11)
            self.assertIn("| error | E_NAME |", output.getvalue())
            self.assertEqual(len(groups["repair"]["warm"]), 10)
            manifest = path.with_suffix(".json")
            meta = json.loads(manifest.read_text())
            for changes in (dict(rounds=2), dict(rounds=11), dict(rounds=12), dict(probe=""),
                            dict(cpus=[]), dict(sources={}), dict(csv_sha256="0"*64)):
                manifest.write_text(json.dumps(meta | changes))
                with self.subTest(change=changes), self.assertRaises(ValueError):
                    m.summary(path)
