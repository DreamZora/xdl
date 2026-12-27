"""Offline checks of application traces, warm edits, resource counts and path probes."""
from hashlib import sha256
import json
import unittest

from . import DESIGNS, HERE, QUERY, VOICE
from .hardware import check, expected
from .oracle import image, sensitivity, trace
from .paths import paths, support
from .project import BUILDS, FORMATS, encoded, fault


def hash_text(text):
    return sha256(text.encode()).hexdigest()


class Consumers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        doc = json.loads((HERE/"results.json").read_bytes())
        cls.designs = doc["designs"]
        if len({doc["tools"][k] for k in BUILDS}) != 3:
            raise ValueError("mixed compiler builds")

    def test_transactions(self):
        for d in DESIGNS:
            record = self.designs[d.top]
            rows, counts = trace(d)
            self.assertEqual(record["image"], hash_text("".join(f"{x:x}\n" for x in image(d))))
            self.assertEqual(counts, record["counts"])
            self.assertEqual(len(rows), record["cycles"])
            self.assertEqual(counts["accepted"], counts["delivered"]+1)
            self.assertEqual(counts["cancelled"], 1)
            self.assertTrue(all(v > 0 for v in counts.values()))
            alt, _ = trace(d, True)
            self.assertEqual(fault(d, rows, alt), record["first"])
            for r, other in zip(rows, alt, strict=True):
                self.assertEqual(r["inputs"], other["inputs"])
            if d == QUERY:
                self.assertEqual([rows[n]["expect"]["reply"] for n in range(257, 261)],
                                 [0x18ee, 0x18ee, 0x18ee, 0x1234])
                self.assertEqual(rows[262]["expect"]["reply"], 0x1234)
            else:
                self.assertEqual(rows[258]["expect"], dict(strobe=1, dac=164))
                self.assertEqual(rows[260]["expect"], dict(strobe=0, dac=128))
                self.assertEqual(rows[262]["expect"], dict(strobe=1, dac=63))

    def test_builds_and_hardware(self):
        for d in DESIGNS:
            record = self.designs[d.top]
            self.assertEqual(set(record["builds"]), set(BUILDS))
            outputs = set()
            for build in record["builds"].values():
                self.assertTrue(build["repeated"] and build["restored"])
                self.assertEqual(build["stale"], "E_STALE_MAP")
                for label in ("new", "old"):
                    rows, _ = trace(d, label == "old")
                    self.assertEqual(hash_text(encoded(rows)), build[label]["stimulus"])
                    outputs.update((label, fmt, build[label]["hashes"][fmt]) for fmt in FORMATS)
            self.assertEqual(len(outputs), 9 if d == QUERY else 7)
            self.assertCountEqual(outputs, [(r["mode"], r["fmt"], r["source"]) for r in record["hardware"]])
            for old in (False, True):
                rows, _ = trace(d, old)
                probes = sensitivity(d, old)
                size = d.inputs[d.data]
                for item in record["hardware"]:
                    if (item["mode"] == "old") != old:
                        continue
                    self.assertEqual(item["observations"], 2*len(rows)-1)
                    self.assertEqual(item["probe_cycles"], 8*size)
                    self.assertEqual(set(item["forwarded"]), set() if old else set(map(str, range(size))))
                    self.assertEqual(item["flops"], sum(v for k, v in item["cells"].items() if k.startswith("SB_DFF")))
                    self.assertEqual(item["from_ram"], list(range(size)) if item["cells"].get("SB_RAM40_4K") else [])
                    for kind, values in (("trace", rows), ("probe", probes)):
                        self.assertEqual(item[kind], hash_text("\n".join(expected(d, values))+"\n"))
                with self.assertRaises(ValueError):
                    check(d, probes, "\n".join(expected(d, probes)[:-1]))
                with self.assertRaises(ValueError):
                    check(d, probes, "\n".join(expected(d, sensitivity(d, not old))))

    def test_lut_ties_and_missing_lane(self):
        lut = dict(type="SB_LUT4", connections=dict(I0=[1], I1=[2], I2=["0"], I3=["1"]),
                   parameters=dict(LUT_INIT="0110"*4))
        self.assertEqual(support(lut), [1, 2])
        lut["connections"]["I0"] = [2]
        self.assertEqual(support(lut), [])  # x XOR x
        def ff(d, q):
            return dict(type="SB_DFF", connections=dict(Q=[q], D=[d], C=[1]))

        ports = dict(clk=dict(bits=[1]), level=dict(bits=list(range(2, 10))),
                     dac=dict(bits=list(range(18, 26))))
        cells = {n: ff(n, n+8) for n in range(2, 18)}
        circuit = dict(cells=cells, ports=ports)
        self.assertEqual(len(paths(circuit, VOICE, False)["forwarded"]), 8)
        cells[10]["connections"]["D"] = [11]
        with self.assertRaisesRegex(ValueError, "same-bit"):
            paths(circuit, VOICE, False)
