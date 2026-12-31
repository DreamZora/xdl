"""Public CLI and event-level regression checks, independent of the retained project."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.assist import assess, Diagnostic
from xumi_tools.assist.events import bit_changes, schedule
from xumi_tools.project import ProjectError
from . import inject, pin_test_copy, pipe, relay


XUMI = Path(os.getenv("XUMI", "target/release/xumi")).resolve()


class Timeline(unittest.TestCase):
    def test_reset_asserted_while_stopped_restarts_release(self):
        domain = dict(clock="c", edge="falling", reset=dict(signal="r", active_high=True,
                                                            mode="async_sync", release_stages=2))
        states = [(1, 1), (1, 0), (0, 0), (0, 1), (1, 0), (0, 0), (1, 0), (0, 0), (1, 0), (0, 0)]
        times, actions = schedule(domain, [dict(inputs=dict(c=c, r=r)) for c, r in states])
        self.assertEqual(times, [1, 3, 4, 6, 8, 10])
        self.assertEqual([a["action"] for a in actions],
                         ["reset", "release_hold", "reset", "release_hold", "release_hold", "capture"])
        self.assertFalse(actions[2]["edge"])

    def test_unknown_not_a_bit(self):
        old = {(1, "after", "q"): dict(bits=None)}
        delta = bit_changes(old, {})
        self.assertEqual(delta["unknown_observations"], 1)
        self.assertEqual(delta["resolved"]["count"], 0)


@unittest.skipUnless(XUMI.is_file(), "build target/release/xumi or set XUMI")
class Replay(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_equal_pin_count_partial_fix(self):
        args, faults = pipe(self.root)
        self.assertEqual(assess(XUMI, **args)["simulation"]["projected_unknown"], 3)
        patches = inject(self.root, faults)
        with self.assertRaises(ProjectError) as error:
            assess(XUMI, **args)
        self.assertEqual(error.exception.code, "E_LOCK")
        pin_test_copy(args["top"], XUMI)
        for (file, draft), corrected in zip(patches.items(), (1, 16), strict=True):
            result = assess(XUMI, **args, replace={file: draft})
            self.assertEqual(result["simulation"]["first"]["bits"], "0x11")
            patch = result["candidate"]
            self.assertEqual(patch["resolved"]["count"], 0)
            self.assertEqual(patch["bits"]["resolved"]["count"], 511)
            self.assertEqual(patch["bits"]["resolved"]["first"]["bits"], hex(corrected))
            self.assertEqual(patch["bits"]["remaining"]["first"]["bits"], hex(17 ^ corrected))
            self.assertEqual(patch["bits"]["introduced"]["count"], 0)

    def test_local_updates_and_ambiguous_storage(self):
        args, faults = relay(self.root)
        inject(self.root, faults)
        query = dict(**args, path="total", sample=65)
        after = assess(XUMI, **query)["query"]
        before = assess(XUMI, **query, phase="before")["query"]
        for result, event in ((after, 65), (before, 62)):
            first = next(r for r in result["rows"] if r["path"] == "Relay.sink.sum")
            self.assertEqual(first["update"]["event"], event)
            self.assertEqual(first["domain"]["clock"], "clk_dst")
        self.assertEqual(after["active"][0]["domain"], "egress")
        self.assertEqual(len(after["active"]), 1)
        data = assess(XUMI, **args, path="data_out", sample=62)["query"]
        self.assertIn("memory", data["stopped"])
        writes = [r for r in data["rows"] if r["path"] == "Relay.queue.data_in"]
        self.assertTrue(writes)
        self.assertTrue(all(r["event"] is None for r in writes))
        both = assess(XUMI, **args, path="offered", sample=41)["query"]
        self.assertEqual(len(both["active"]), 2)
        reset = assess(XUMI, **args, path="offered", sample=1)["query"]
        self.assertEqual(reset["rows"][-1]["update"]["action"], "reset")
        self.assertNotIn("driver", reset["rows"][-1])

    def test_snapshot_mismatch(self):
        args, faults = relay(self.root)
        baseline = self.root/"baseline.json"
        result = assess(XUMI, **args)
        baseline.write_text(json.dumps(result))
        self.assertEqual(assess(XUMI, **args, baseline=baseline), result)
        for file in (faults[0][0], args["events"]):
            saved = file.read_bytes()
            file.write_bytes(saved+b" ")
            with self.assertRaises(Diagnostic) as error:
                assess(XUMI, **args, baseline=baseline)
            self.assertEqual(error.exception.detail["code"], "E_STALE")
            file.write_bytes(saved)

    def test_same_instant_two_pins(self):
        args, _ = relay(self.root)
        events = args["events"]
        row = json.loads(events.read_text().splitlines()[0])
        row["expect"].update(total=1, recent=2)
        events.write_text(json.dumps(row)+"\n")
        r = assess(XUMI, **args, witnesses=1)
        self.assertEqual({e["signal"] for e in r["simulation"]["first_event_differences"]},
                         {"total", "recent"})
        self.assertEqual(r["simulation"]["omitted_groups"], 1)
        self.assertEqual(r["simulation"]["first"]["signal"], r["diagnostic"]["event"]["signal"])

    def test_public_command(self):
        args, _ = pipe(self.root)
        cmd = ["python3", "-m", "xumi_tools.assist", args["top"], "--compiler", XUMI,
               "--events", args["events"], "--event", "4", "--path", "sum"]
        report = json.loads(subprocess.check_output(cmd, timeout=15))
        self.assertEqual(report["simulation"]["differences"], 0)
        self.assertEqual(report["query"]["event"], 4)
        p = subprocess.run([*cmd, "--sim", args["events"]], capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 2)
