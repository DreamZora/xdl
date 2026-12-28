"""Verify the archive offline. Counterexamples stay in memory and never create a cgroup."""
from copy import deepcopy
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from . import HERE, partition_snapshot, report


def fixture(index):
    # Keep the command schema and identities. Replace placement, load and
    # waiting data to test the validator independently of a privileged host.
    row = report.read(HERE/"shared"/f"{index+1}.json.gz")
    row["mode"] = "partition"
    row["partitions"] = [["isolated", "10,12,26,28", "10,12,26,28"] for _ in range(360)]
    env = row["preflight"]
    env["groups"] = [[10, 26], [12, 28]]
    env["available"] = [10, 12, 26, 28]
    for w in env["windows"]:
        w["ticks"] = {str(k): dict(idle=500, total=500) for k in env["available"]}
        for s in w["samples"]:
            s.update(processes={}, load1=1)
    for s in row["samples"]:
        s.update(processes={}, load1=1)
        for v in s.get("siblings", {}).values():
            v.update(idle=500, total=500)
    for trials in row["runs"].values():
        for trial in trials:
            for phases in trial["values"].values():
                for phase in phases.values():
                    phase["wait"] = 0
    return row


class Partition(TestCase):
    def test_real_partition_evidence(self):
        folder = HERE/"partition"
        data = report.collect(folder)
        self.assertEqual(data, report.read(folder/"summary.json"))
        self.assertFalse(data["quiet"])
        self.assertTrue(data["release"]["removed"])
        first, second = data["windows"]
        for row in (first, second):
            self.assertEqual(row["sibling_busy"], 0)
            self.assertGreaterEqual(row["peak_load"], 8)
            self.assertIn("xmake", row["tools"])
        for case in ("r6c", "n4b"):
            self.assertFalse(data["memory"][case]["review"])
            for row in (first, second):
                self.assertLess(max(row["results"][case]["wait_fraction"].values()), .001)
            for metric in ("wall", "cpu_ns"):
                self.assertFalse(first["results"][case][metric]["within"])
                self.assertTrue(second["results"][case][metric]["within"])
                self.assertEqual(data["results"][case][metric],
                                 dict(equivalent=False, direction="uncertain", tail_risk=False))

    def test_snapshot_requires_effective_and_exclusive_sets(self):
        files = {
            "/proc/self/cgroup": "0::/test",
            "/sys/fs/cgroup/test/cpuset.cpus.partition": "isolated",
            "/sys/fs/cgroup/test/cpuset.cpus.effective": "10,12,26,28",
            "/sys/fs/cgroup/test/cpuset.cpus.exclusive.effective": "10,12,26,28",
        }
        with patch.object(Path, "read_text", lambda p: files[str(p)]+"\n"):
            expected = ["isolated", "10,12,26,28", "10,12,26,28"]
            self.assertEqual(partition_snapshot(), expected)
            with patch.dict(files, {"/proc/42/cgroup": "0::/test"}):
                self.assertEqual(partition_snapshot(42), expected)
            with patch.dict(files, {"/proc/42/cgroup": "0::/other"}), self.assertRaises(ValueError):
                partition_snapshot(42)
            for key in list(files)[1:]:
                with self.subTest(file=key), patch.dict(files, {key: ""}), self.assertRaises(ValueError):
                    partition_snapshot()

    def test_each_window_must_keep_its_partition(self):
        for index in (0, 1):
            base = fixture(index)
            self.assertTrue(report.window(base, index, "partition")["quiet"])
            for fault in ("missing", "extra", "cpus", "mode", "effective", "exclusive"):
                row = deepcopy(base)
                checks = row["partitions"]
                if fault == "missing":
                    checks.pop()
                elif fault == "extra":
                    checks.append(checks[0])
                elif fault == "cpus":
                    row["preflight"]["available"].append(29)
                elif fault == "mode":
                    checks[0][0] = "member"
                elif fault == "effective":
                    checks[179][1] = "10,12,26"
                else:
                    checks[-1][2] = "10,12,26,29"
                with self.subTest(index=index, fault=fault), self.assertRaises(ValueError):
                    report.window(row, index, "partition")

    def test_release_required_and_bounded(self):
        records = {"1.json.gz": fixture(0), "2.json.gz": fixture(1),
                   "rss.json": report.read(HERE/"shared/rss.json")}
        release = dict(removed=True, before="0-31", after="0-31", elapsed=600, exit=0, cpus="10,12,26,28")
        folder = Path("partition")
        with patch.object(report, "read", side_effect=lambda path: records[path.name]):
            records["release.json"] = release
            self.assertTrue(report.collect(folder)["quiet"])
            live = sum(records[f"{i}.json.gz"]["samples"][-1]["seconds"] for i in (1, 2))
            for fault in (dict(exit=1), dict(exit=False), dict(cpus="10,26"),
                          dict(removed=False), dict(before="0-30"), dict(after="0-30"),
                          dict(before="0-30", after="0-30"), dict(elapsed=0), dict(elapsed=600.01),
                          dict(elapsed=True), dict(elapsed="600"), dict(elapsed=live)):
                records["release.json"] = {**release, **fault}
                with self.subTest(fault=fault), self.assertRaises(ValueError):
                    report.collect(folder)

    def test_exclusive_partition_alone_does_not_qualify_as_quiet(self):
        base = fixture(0)
        for fault in ("load", "tool", "pre_busy", "sibling", "wait"):
            row = deepcopy(base)
            if fault == "load":
                row["samples"][0]["load1"] = 8
            elif fault == "tool":
                row["preflight"]["windows"][2]["samples"][4]["processes"] = {"rustc": 1}
            elif fault == "pre_busy":
                row["preflight"]["windows"][1]["ticks"]["10"]["idle"] = 450
            elif fault == "sibling":
                row["samples"][-1]["siblings"]["26"]["idle"] = 450
            else:
                for trial in row["runs"]["r6c"]:
                    for s in trial["values"]["R"].values():
                        s["wait"] = (s["wall"]+99)//100
            with self.subTest(fault=fault):
                self.assertFalse(report.window(row, 0, "partition")["quiet"])
