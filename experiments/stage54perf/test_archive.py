"""Offline replay of both latency summaries and fixture checksums."""
from hashlib import sha256
import json
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.project import digest
from .__main__ import ROUNDS, schedule, summarize
from .fixture import sources
from .probe import BASE
from . import isolate


class Archive(unittest.TestCase):
    def test_reports(self):
        root = Path(__file__).resolve().parent
        initial = self.validate(root / "binding")
        scoped = self.validate(root / "scopes")
        extra = json.loads((root / "scopes" / "first-error.json").read_text())
        self.assertEqual(extra["compiler"], scoped["compilers"]["new"])
        self.assertEqual(extra["diagnostic"], scoped["proof"]["roots"]["error"])
        batches = extra["batches"]
        self.assertEqual([tuple(b) for b in batches], list(permutations(isolate.MODES))*2)
        self.assertTrue(all(len(v) == 8 and min(v) > 0 for b in batches for v in b.values()))
        self.assertEqual(isolate.summarize(batches), extra["us"])
        self.assertEqual(initial["proof"], scoped["proof"])
        self.assertEqual(initial["inputs"], scoped["inputs"])
        self.assertEqual(initial["compilers"]["old"], scoped["compilers"]["old"])
        self.assertNotEqual(initial["compilers"]["new"], scoped["compilers"]["new"])

    def test_identity_rerun(self):
        root = Path(__file__).resolve().parent
        initial = json.loads((root / "scopes/main.json").read_text())
        audit = json.loads((root / "identity/audit.json").read_text())
        previous = json.loads((root / "scopes/audit.json").read_text())
        for key in ("compiler", "python", "scopes"):
            self.assertEqual(audit[key], previous[key])
        self.assertEqual(audit["identity"], dict(private="bench.base", normalized=True,
                                                 hardlink="E_EXTENSION", restored=True))
        for name in ("main", "recheck"):
            run = json.loads((root / f"identity/{name}.json").read_text())
            self.assertEqual(run["inputs"], initial["inputs"])
            self.assertEqual(run["proof"], {"lock": initial["proof"]["lock"]})
            self.assertEqual(run["compilers"], {"new": initial["compilers"]["new"]})
            self.assertEqual(run["host"]["cpu"], initial["host"]["cpu"])
            self.assertEqual(run["summary"], summarize(run["rows"]))
            self.assertEqual(len(run["rows"]), ROUNDS)
            for n, row in enumerate(run["rows"]):
                self.assertEqual(row["group"], "lock")
                self.assertEqual(row["round"], n)
                self.assertEqual(row["order"], dict(schedule(n))["lock"])
                for side in ("a", "b"):
                    vals = row[side]
                    self.assertTrue(all(type(v) is int and v > 0 for v in vals.values()))
                    self.assertEqual(vals["lock"], vals["resolve"]+vals["verify"])

    def validate(self, folder):
        record, repeat, audit = [json.loads((folder / f"{name}.json").read_text())
                                 for name in ("main", "recheck", "audit")]
        for key in ("compilers", "inputs", "proof"):
            self.assertEqual(record[key], repeat[key])
        self.assertEqual(audit["compiler"], record["compilers"]["new"])
        self.assertNotEqual(record["compilers"]["old"], record["compilers"]["new"])
        self.assertEqual(record["host"]["cpu"], repeat["host"]["cpu"])
        rows = [(n, key, order) for n in range(ROUNDS) for key, order in schedule(n)]
        for result in (record, repeat):
            self.assertEqual([(r["round"], r["group"], r["order"]) for r in result["rows"]], rows)
            for row in result["rows"]:
                self.assertEqual(row["a"].keys(), row["b"].keys())
                for side in ("a", "b"):
                    vals = row[side]
                    self.assertTrue(all(type(v) is int and v > 0 for v in vals.values()))
                    if row["group"] == "lock":
                        self.assertEqual(vals["lock"], vals["resolve"]+vals["verify"])
                    else:
                        self.assertLess(vals["first"], vals["nonzero"])
            self.assertEqual(result["summary"], summarize(result["rows"]))
        proof = record["proof"]
        self.assertEqual(proof["exact"], proof["roots"])
        self.assertEqual(proof["plain"]["cli"], proof["exact"]["cli"])
        payload = "".join(json.dumps(r, sort_keys=True, separators=(",", ":"))+"\n" for r in BASE)
        self.assertEqual(sha256(payload.encode()).hexdigest(), proof["plain"]["cli"])
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            for mode in ("plain", "exact", "pinned", "extension"):
                cwd = work / mode
                cwd.mkdir()
                sources(cwd, mode != "plain")
                for path in cwd.rglob("*"):
                    if path.is_file():
                        self.assertEqual(digest(path), record["inputs"][path.relative_to(work).as_posix()])
        self.assertEqual(audit["session"]["exact"], audit["session"]["override"])
        self.assertEqual(audit["session"]["roots"], dict(opens=4, probes=8, missing=4))
        for phase in ("resolve", "verify"):
            pinned = audit["python"]["pinned"][phase]
            package = audit["python"]["extension"][phase]
            self.assertEqual(len(package.keys() - pinned.keys()), 2)
            self.assertTrue(all(key.endswith("/package.toml") for key in package.keys() - pinned.keys()))
        if folder.name == "scopes":
            scopes = audit["scopes"]
            self.assertEqual(scopes["calls"], {"extension": ["source-graph"], "pinned": ["sources"]})
            self.assertEqual(scopes["failures"], {"Multiply.xdl": "E_LOCK", "package.toml": "E_EXTENSION"})
        return record
