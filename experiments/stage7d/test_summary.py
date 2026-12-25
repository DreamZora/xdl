"""Reject partial or mismatched performance inventories before reporting medians."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from .cases import EXTENDED
from .summary import read, summarize
from .summary_2a import edit_table, validate
from .summary_2c import recheck
from .measure import digest


class Inventory(unittest.TestCase):
    def test_pair_and_edit_schedule(self):
        root = Path(__file__).resolve().parents[2] / "docs/measurements/stage-7d2a"
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name in ("interactive", "interactive-repeat", "transport", "edits-paired"):
                for suffix in (".csv", ".json"):
                    (work / (name+suffix)).write_bytes((root / (name+suffix)).read_bytes())
            rounds = validate(work)
            path = work / "edits-paired.csv"
            with redirect_stdout(StringIO()):
                edit_table(path, rounds)
                path.write_text(path.read_text().replace(",baseline,", ",candidate,", 1))
                with self.assertRaisesRegex(ValueError, "unbalanced"):
                    edit_table(path, rounds)
            with self.assertRaisesRegex(ValueError, "data changed"):
                validate(work)
            meta = json.loads(path.with_suffix(".json").read_text())
            meta.update(candidate="f"*64, csv_sha256=digest(path))
            path.with_suffix(".json").write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, "compiler pair"):
                validate(work)

    def test_arithmetic_recheck_uses_same_binaries_and_balanced_order(self):
        root = Path(__file__).resolve().parents[2] / "docs/measurements/stage-7d2c"
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            work = Path(tmp)
            repeat = work / "recheck"
            repeat.mkdir()
            for name in ("sampling.json", "edits-paired.json"):
                (work / name).write_bytes((root / name).read_bytes())
            for path in (root / "recheck").iterdir():
                (repeat / path.name).write_bytes(path.read_bytes())
            recheck(work)
            path = repeat / "paired.csv"
            data = path.read_text()
            path.write_text(data.replace(",baseline,", ",candidate,", 1))
            with self.assertRaisesRegex(ValueError, "ordinary probes or order"):
                recheck(work)
            path.write_text(data)
            path = repeat / "profile.json"
            meta = json.loads(path.read_text())
            path.write_text(json.dumps(meta | {"ordinary": meta["instrumented"]}))
            with self.assertRaisesRegex(ValueError, "identity"):
                recheck(work)

    def test_cross_suite_and_partial_run(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "replay.json").write_text(
                json.dumps(dict(compiler="same", suite="extended", rounds=7)))
            (root / "profile.json").write_text(json.dumps(dict(compiler="same")))
            for suite in ("base", "extended"):
                with self.assertRaisesRegex(ValueError, "inconsistent suite"):
                    summarize(root, suite)
            (root / "profile.json").write_text(json.dumps(dict(compiler="same", suite="extended")))
            (root / "replay.csv").write_text("case,round,engine\npipe,1,rust\n")
            with self.assertRaisesRegex(ValueError, "inventory"):
                summarize(root, "extended")

    def test_detect_duplicated_round_and_changed_reference(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "profile.csv"
            n, digest = EXTENDED["pipe"]
            first = f"case,round,samples,vector_sha256\npipe,1,{n},{digest}\n"
            for second, reason in ((f"pipe,1,{n},{digest}", "duplicate rounds"),
                                   (f"pipe,2,{n},different", "changed reference")):
                path.write_text(first + second + "\n")
                with self.assertRaisesRegex(ValueError, reason):
                    read(path, ("case",), [("pipe",)], 2, EXTENDED)
