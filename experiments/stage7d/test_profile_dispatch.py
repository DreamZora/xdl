"""Keep input checks and drives inside the instrumented dispatch residual."""

from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import profile


class Dispatch(unittest.TestCase):
    def test_probe_rejects_incomplete_or_overlapping_intervals(self):
        row = dict(samples=1, instrumented=True, encoded_bytes=1, kernel_ns=10,
                   settle_ns=2, commit_ns=1, observe_ns=2, dispatch_ns=5)

        def probe(**parts):
            result = CompletedProcess([], 0, json.dumps(row | parts), b"")
            with patch.object(profile.subprocess, "run", return_value=result):
                return profile.probe("probe", None, 1, b"x", True)

        self.assertEqual(probe(), row)
        self.assertEqual(probe(validate_ns=0, drive_ns=5)["drive_ns"], 5)
        for parts in (dict(validate_ns=1), dict(drive_ns=2),
                      *(dict(validate_ns=t, drive_ns=2) for t in (None, -1, True, 1.0, "1", 4))):
            with self.subTest(parts=parts), self.assertRaisesRegex(ValueError, "dispatch"):
                probe(**parts)

    def test_csv_leaves_unavailable_timings_blank(self):
        raw = dict(samples=1, nodes=1, build_ns=1, model_ns=1, decode_ns=1,
                   kernel_ns=1, check_ns=1, encode_ns=1, encoded_bytes=1)
        debug = dict(nodes=1, kernel_ns=10, settles=1, settle_ns=2, commit_ns=1,
                     observe_ns=2, dispatch_ns=5, allocations=0, allocated_bytes=0)
        case = profile.workloads()[0]
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            path = Path(tmp) / "profile.csv"
            argv = ["profile", "--compiler", tmp, "--ordinary", tmp, "--instrumented", tmp,
                    "--csv", str(path), "--rounds", "1"]
            for parts, expected in (({}, ["", ""]), (dict(validate_ns=2, drive_ns=0), ["2", "0"])):
                with (patch("sys.argv", argv), patch.object(profile, "digest", return_value="sha"),
                      patch.object(profile, "workloads", return_value=[case]),
                      patch.object(profile, "prepare", return_value=(1, b"x", None, "sha")),
                      patch.object(profile, "transfer", return_value=1),
                      patch.object(profile, "probe", side_effect=[raw, debug | parts])):
                    profile.main()
                with path.open() as f:
                    header, result = csv.reader(f)
                self.assertEqual(header[-2:], ["validate_ns", "drive_ns"])
                self.assertEqual(result[-2:], expected)
