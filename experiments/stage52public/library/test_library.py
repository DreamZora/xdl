"""Reconstruct the held-token observations and four first differences off-line."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from ...stage5.runner import edit
from . import REPLACED, STD, cases, cmd, faults


def observe(case, fault=None):
    """The Nth most recent enabled input after reset becomes the output."""
    history = []
    for x, *_ in case.vectors:
        if case.name == "CountTop":
            bits = list(f'{x["data_in"]:0{case.params["W"]}b}'[::-1])
            if fault == "pair":
                bits[2:4] = bits[0:2]
            if fault == "duplicate":
                bits[56:64] = bits[48:56]
            yield {"count": bits.count("1")}
            continue
        n = case.params["N"]
        if x["rst"]:
            history.clear()
        elif x["advance"] or fault == "pause":
            value = x["data_in"] ^ int(fault == "payload")
            history.append(value if x["valid_in"] else None)
        token = history[-n] if len(history) >= n else None
        yield {"valid_out": int(token is not None), "data_out": token or 0}


class Library(TestCase):
    def test_reference_and_first_differences(self):
        failures = set()
        for case, coverage in cases():
            self.assertGreater(min(coverage.values()), 0)
            rows = list(observe(case))
            self.assertEqual(rows, [r[1] for r in case.vectors])
            if case.name == "DelayTop":
                self.assertEqual(rows[:-1], [pre for _, _, pre in case.vectors[1:]])
            for fault, (_, _, _, expected) in faults(case, False).items():
                failures.add(fault)
                actual = next((n, "after", key, want[key], got[key])
                              for n, (want, got) in enumerate(zip(rows, observe(case, fault), strict=True), 1)
                              for key in want if want[key] != got[key])
                self.assertEqual(actual, expected)
                self.assertEqual(actual, faults(case, True)[fault][-1])
        self.assertEqual(failures, {"pair", "duplicate", "pause", "payload"})

    def test_only_library_bodies_change(self):
        for case, _ in cases():
            with TemporaryDirectory() as directory:
                snapshots, commands = [], []
                for native in (False, True):
                    work = Path(directory)/str(native)
                    commands.append(cmd("xumi", work, case, native))
                    snapshots.append({p.relative_to(work): p.read_bytes() for p in work.rglob("*.xum")})
                    for path, old, new, _ in faults(case, native).values():
                        source = (work/path).read_text()
                        self.assertNotEqual(edit(source, old, new), source)
                self.assertEqual(*commands)
                left, right = snapshots
                self.assertEqual(left.keys(), right.keys())
                changed = {key for key in left if left[key] != right[key]}
                self.assertEqual(changed, {STD/name for name in REPLACED if STD/name in left})
                for key in changed:
                    self.assertEqual(left[key].split(b"{")[0], right[key].split(b"{")[0])
