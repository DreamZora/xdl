"""Check the precommitted contracts, evidence and partial fixes."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from . import HERE, ORDER, MODULES, mask, material, sequential, sign, vectors
from .freeze import freeze
from .score import PHASES, TEMPLATE, delta, score

ANSWERS = HERE/"answers"
XUMI = Path("target/release/xumi").resolve()


def session(name):
    return json.loads((ANSWERS/name/"session.json").read_text())


class Repair(unittest.TestCase):
    def test_freeze_checks_by_default_and_never_truncates_a_snapshot(self):
        cmd = [sys.executable, "-m", "experiments.round4.repair.freeze"]
        check = subprocess.check_output(cmd, text=True)
        self.assertIn("matched sealed workloads", check)
        with TemporaryDirectory() as folder:
            path = Path(folder)/"snapshot.json"
            subprocess.check_call([*cmd, "--json", path])
            self.assertEqual(path.read_bytes(), (HERE/"frozen.json").read_bytes())
            path.write_text("retained")
            replay = subprocess.run([*cmd, "--json", path], capture_output=True, text=True)
            self.assertNotEqual(replay.returncode, 0)
            self.assertIn(str(path), replay.stderr)
            self.assertEqual(path.read_text(), "retained")

    def test_workloads(self):
        self.assertEqual(freeze(), json.loads((HERE/"frozen.json").read_text()))
        self.assertEqual(mask(dict(width_code=1, offset=2, valid=1, ready=0, data=0xDEADBEEF)),
                         dict(offer=1, fire=0, strb=12, payload=0xBEEF0000))
        self.assertEqual(sign(dict(x=128, y=128, a=128, b=128, c=0, d=1)),
                         dict(row0=32768, row1=130944))

    def test_hold_then_replace(self):
        rows = list(vectors("bus", True))
        held, take = rows[3:5]
        self.assertEqual(held["before"], held["expect"])
        self.assertEqual(held["expect"]["offer"], 1)
        for channel in ("addr", "data"):
            self.assertEqual(held["inputs"][channel+"_in"], take["inputs"][channel+"_in"])
            self.assertEqual(take["expect"][channel+"_out"], held["inputs"][channel+"_in"])
        self.assertEqual(take["expect"]["offer"], 1)

    def test_last_byte_stall(self):
        pins = [dict(rst=0, start=1, ready=int(i != 4), frame=0x80123456) for i in range(6)]
        rows = list(sequential("last", pins))
        self.assertEqual(rows[4]["expect"], dict(valid=1, last=1, done=0, data=128))
        self.assertEqual(rows[5]["before"], dict(valid=1, last=1, done=1, data=128))
        self.assertEqual(rows[5]["expect"], dict(valid=0, last=0, done=0, data=0))

    def test_paired_issue(self):
        self.assertEqual(tuple(sorted(ORDER, key=lambda k: session(k)["started_ns"])), ORDER)
        for task in MODULES:
            plain, trace = (session(task+"-"+trial) for trial in ("plain", "trace"))
            self.assertIn("E_MISMATCH", plain["feedback"])
            self.assertTrue(trace["feedback"].startswith(plain["feedback"]+"首差输出的静态驱动路径"))
            self.assertEqual(plain["submitted"]["first"]["sha256"], trace["submitted"]["first"]["sha256"])

    def test_submitted_evidence(self):
        frozen = json.loads((HERE/"frozen.json").read_text())
        scores = json.loads((HERE/"results.json").read_text())["scores"]
        self.assertEqual(tuple(scores), ORDER)
        for name in ORDER:
            task = name.split("-")[0]
            record, base = session(name), material(task, sealed=True)
            self.assertFalse(record["changed_tools"] or record["extra_files"])
            check, = record["checks"]
            self.assertEqual((check["phase"], check["feedback"]), ("before", "公开检查通过"))
            previous = check["elapsed_ns"]
            for phase in PHASES:
                sub = record["submitted"][phase]
                self.assertTrue(0 < check["tool_ns"] == sub["tool_ns"] <= previous < sub["elapsed_ns"] <= 300*10**9)
                previous = sub["elapsed_ns"]
                edits = {p.name: p.read_text() for p in (ANSWERS/name/phase).iterdir()}
                self.assertEqual(edits.keys(), {Path(k).with_suffix(".xdl").name for k in TEMPLATE[task]})
                answer = base | edits
                hashes = {k: sha256(v.encode()).hexdigest() for k, v in answer.items()}
                self.assertEqual(hashes, sub["sha256"])
                self.assertEqual(hashes, record["submitted"]["first"]["sha256"])
                grades = scores[name][phase]
                self.assertEqual(delta(base, answer), grades["files"])
                self.assertFalse(grades["outside"])
                self.assertEqual(grades["result"], "pass")
                self.assertEqual(grades["checked"], frozen[task]["hidden"]["samples"])
                self.assertEqual(grades["trace_sha256"], scores[task+"-plain"]["first"]["trace_sha256"])
                self.assertGreater(grades["score_wait_ns"], 0)

    @unittest.skipUnless(XUMI.is_file(), "build release for real simulation")
    def test_partial_repairs_still_fail(self):
        failures = {
            "Mask.xum": "33 phase=after signal=strb", "Store.xum": "417 phase=after signal=strb",
            "Join.xum": "5 phase=after signal=offer", "Slot.xum": "3 phase=after signal=offer",
            "Dot.xum": "627 phase=after signal=row1", "Tile.xum": "629 phase=after signal=row1",
            "Cursor.xum": "19 phase=before signal=done", "Readout.xum": "4 phase=after signal=last",
        }
        for task in MODULES:
            for filename in sorted(TEMPLATE[task]):
                with self.subTest(task=task, fixed=filename):
                    draft = material(task)
                    draft[filename] = (ANSWERS/(task+"-plain")/"first"/Path(filename).with_suffix(".xdl")).read_text()
                    report, _ = score(task, draft, XUMI)
                    self.assertEqual(report["result"], "mismatch", report)
                    self.assertIn("E_MISMATCH: sample "+failures[filename]+" ", report["error"])
