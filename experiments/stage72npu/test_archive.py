"""Offline comparison of the two full N4b release runs."""
from copy import deepcopy
import unittest

from . import HERE, compare, load, pins


def observables(report):
    """Omit durations, peaks, executable identity and hashes of run-specific logs."""
    data = deepcopy(report)
    for name in ("compiler_sha256", "version", "evidence", "runner_revision"):
        del data[name]
    del data["tools"]["xdl"], data["recovery"]["compiler_sha256"]
    for row in data["sv"].values():
        del row["compile_ns"], row["run_ns"]
        for key in ("ir", "sv"):
            del row[key]["ns"], row[key]["peak_kib"]
    cost = data["cost"]
    for name in ("board", "cache", "poll", "recovery"):
        del cost[name]["ns"], cost[name]["peak_kib"]
    for key in ("ns", "peak_kib", "samples_per_s"):
        del cost["batch"][key]
    for row in cost["session"].values():
        del row["ns"]
    return data


class Archive(unittest.TestCase):
    def test_static_runs(self):
        preview = load(HERE/"preview.json")
        rc = load(HERE/"rc.json")
        for record, version, digest in (
            (preview, "0.6.0", "5011bb6bf4b8302698572d7b216deaf83d9b51e46974fb496756e112115ea616"),
            (rc, "1.0.0-rc.1", "3ce5676c5fca6ea6b6458741b53cf58985a843a4c4d7447a9ca09dbcdca2b32a"),
        ):
            self.assertEqual(record["tools"]["xdl"], dict(sha256=digest, version="xdl "+version))
            self.assertEqual(record["version"], "xdl "+version)
            self.assertEqual(record["compiler_sha256"], digest)
            self.assertEqual(record["recovery"]["compiler_sha256"], digest)
            self.assertEqual(record["status"], "passed")
            self.assertTrue(record["static_verified"])
            self.assertFalse(record["quick"])
            self.assertEqual(record["inputs"], pins())
            self.assertEqual(sum(v["samples"] for v in record["sv"].values()), 37329)
            self.assertEqual(set(record["projects"]), {"poll", "irq", "poll_retry", "irq_retry"})
            self.assertEqual(set(record["sv"]), set(record["projects"]))
            self.assertEqual(len(record["cache"]), 10)
            self.assertEqual(record["recovery"]["samples"], 20735)
            self.assertFalse(record["n5"]["rebuilt"])
        compare(observables(rc), observables(preview), "release")

    def test_unchanged_final_memory_does_not_hide_early_completion(self):
        old = observables(load(HERE/"preview.json"))
        changed = deepcopy(old)
        changed["projects"]["irq_retry"]["attempts"][0]["response"] -= 1
        with self.assertRaisesRegex(ValueError, "response"):
            compare(changed, old, "fault")
