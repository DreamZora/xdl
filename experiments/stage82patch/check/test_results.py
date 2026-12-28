"""Independently reconstruct hardware stdout and known-bit event hashes offline."""
from hashlib import sha256
import json
import unittest

from ..oracle import fingerprint, ports, replay, report
from . import FILES, FORMATS, HERE, SEAL, digest
from .__main__ import stable


def traces(rows, modified):
    data, display = sha256(), sha256()
    widths = ports(modified)[1]

    def line(record):
        data.update((json.dumps(record, sort_keys=True, separators=(",", ":"))+"\n").encode())

    n = 0
    for _, after, before in rows:
        for pins in (before, after, after):
            n += 1
            line(dict(event=n, after={key: dict(known=(1 << width)-1, value=pins[key])
                                      for key, width in widths.items()}))
            display.update((" ".join(format(pins[key], f"0{width}b")
                                     for key, width in widths.items())+"\n").encode())
    line(dict(checked=0, engine="interpreter", events=n, status="ok"))
    return data.hexdigest(), display.hexdigest()


class Archive(unittest.TestCase):
    def setUp(self):
        self.result = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(set(self.result["phases"]), {"initial", "modified"})

    def test_clean(self):
        self.assertFalse(self.result["short"])
        self.assertEqual(self.result["identity"]["reference"], SEAL)
        self.assertEqual(digest(HERE.parent/"expected.json"), SEAL)
        for phase, result in self.result["phases"].items():
            modified = phase == "modified"
            self.assertEqual(result["sources"], {f: digest(HERE.parent/phase/f) for f in FILES})
            self.assertEqual(set(result["modes"]), {"normal", "post-off"} if modified else {"normal"})
            for mode, data in result["modes"].items():
                rows, counts = replay(modified, force_old=mode == "post-off")
                event, raw = traces(rows, modified)
                self.assertEqual(data["trace"], fingerprint(rows))
                self.assertEqual(data["counts"], counts)
                self.assertEqual((data["cycles"], data["events"]), (701, 2103))
                self.assertEqual(data["events_sha256"], event)
                self.assertEqual(data["implicit"]["status"], "rejected")
                self.assertIn("E_TARGET", data["implicit"]["diagnostic"])
                self.assertIn("E_TARGET: LLVM ORC does not support memory cells", data["orc"])
                hardware = data["hardware"]
                self.assertEqual(hardware["bank"]["mode"], "read_now" if modified else "read_old")
                self.assertEqual(set(hardware["results"]), set(FORMATS))
                for fmt in FORMATS:
                    result_fmt = hardware["results"][fmt]
                    self.assertEqual(result_fmt["trace"], raw)
                    self.assertIsNone(result_fmt["first"])
                    cost = result_fmt["cost"]
                    self.assertEqual(cost["flops"], 89+modified)
                    self.assertEqual(cost["flops"] + cost["combinational"],
                                     sum(v for k, v in cost["cells"].items() if k != "$scopeinfo"))

    def test_injections(self):
        refs = report()
        for phase, result in self.result["phases"].items():
            modified = phase == "modified"
            first = refs["modified" if modified else "original"]["first"]
            faults = result["faults"]
            detected = faults["detected"]
            self.assertEqual(len(detected), 9 if modified else 6)
            self.assertEqual(faults["model_only"], sorted(set(first)-detected.keys()))
            for name, checks in detected.items():
                self.assertEqual(checks["first"], first[name])
                self.assertEqual(checks["trace"], traces(replay(modified, name)[0], modified)[1])
                self.assertNotEqual(checks["warm"], faults["baseline"])
                self.assertEqual(checks["restored"], faults["baseline"])
            self.assertEqual(faults["rejected"]["width"]["code"], "E_TYPE")
            self.assertEqual(faults["rejected"]["restored"], faults["baseline"])

    def test_compare_keeps_evidence(self):
        original = stable(self.result)
        self.result["identity"]["compiler"] = "rebuild"
        mode = self.result["phases"]["modified"]["modes"]["normal"]
        mode["observations"]["events"]["ns"] += 1
        self.assertEqual(original, stable(self.result))
        mode["hardware"]["results"]["rtlil"]["trace"] = "changed"
        self.assertNotEqual(original, stable(self.result))
