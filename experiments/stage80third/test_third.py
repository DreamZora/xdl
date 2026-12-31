"""Recompute the two sealed applications and audit the recorded replays offline."""
from hashlib import sha256
import json
import unittest

from ..stage78lang.replay import digest, fingerprint
from ..stage80select import compare, unpack
from ..stage80select import HERE as SELECT
from ..stage80select.checked import LIBRARY
from . import ALARMS, FROZEN, HERE, PADS, TASKS, WORDS, binary, consensus
from .__main__ import SEALED, VERSIONS, source


def trace(task, rows, loss="none"):
    """Reconstruct observed RC2 loss patterns separately from the sealed specification."""
    data, flag = task.outputs
    observed = []
    for bits, value in rows:
        row = {data: value[:-1], flag: value[-1]}
        addr = bits[-(task.n-1).bit_length():]
        if task == PADS:
            bad = {"none": (), "mapped": ("x00",), "gates": ("x00", "1x1")}
            masked = bits[-4] == "0"
        else:
            bad = {"none": (), "mapped": ("1x11",),
                   "gates": ("1x11", "x000", "x001", "x00x", "x010", "x0x0")}
            masked = False
        if not masked and ("x" in addr if loss == "raw" else addr in bad[loss]):
            row[flag] = "x"
        observed.append(row)
    return dict(lost=compare(task, rows, observed), trace=fingerprint(observed))


class Third(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads((HERE/"results.json").read_bytes())

    def test_circuit_examples(self):
        sensed = binary(0x4b)
        pins = WORDS + sensed
        # A zero reference is supported. The strobe does not gate the diagnostic bits.
        self.assertEqual(consensus(PADS.model, pins+"1000"), sensed+"1")
        self.assertEqual(consensus(PADS.model, pins+"1101"), sensed+"0")
        self.assertEqual(consensus(PADS.model, pins+"0100"), binary(0x7b4)+"0")
        self.assertEqual(consensus(PADS.model, pins+"100x")[-1], "1")
        self.assertEqual(consensus(PADS.model, pins+"110x")[-1], "x")
        blocked = binary(0x53) + binary(0)
        self.assertEqual(consensus(ALARMS.model, blocked+"1010"), binary(0x53)+"0")
        self.assertEqual(consensus(ALARMS.model, blocked+"11xx"), binary(0x53)+"1")
        self.assertEqual(consensus(ALARMS.model, blocked+"101x"), binary(0x53)+"x")
        self.assertEqual(consensus(ALARMS.model, "0"*11 + "1"*11 + "1010"), binary(1024)+"0")

    def test_seal(self):
        self.assertEqual(self.report["sealed"], SEALED)
        self.assertEqual(self.report["candidate"], FROZEN)
        for folder, files in ((HERE, SEALED), (LIBRARY, FROZEN)):
            for path, sha in files.items():
                self.assertEqual(digest(folder/path), sha)
        self.assertEqual(self.report["identity"],
                         json.loads((SELECT/"results.json").read_bytes())["identity"])
        self.assertEqual(set(self.report["tasks"]), {t.name for t in TASKS})
        self.assertEqual(set(self.report["tools"]), {"yosys", "iverilog", "vvp"})

    def test_known_and_repair(self):
        for task in TASKS:
            rows = list(task.rows())
            self.assertEqual(len({bits for bits, _ in rows}), len(rows))
            known = [(b, q) for b, q in rows if "x" not in b]
            records = [dict(sample=i, before=None, after=unpack(task.outputs, want))
                       for i, (_, want) in enumerate(known, 1)]
            versions = self.report["tasks"][task.name]
            self.assertEqual(set(versions), set(VERSIONS))
            for version, data in versions.items():
                text = source(task, version)
                self.assertEqual(data["source"], sha256(text.encode()).hexdigest())
                self.assertEqual(data["lines"], len(text.splitlines()))
                self.assertEqual((data["rows"], data["known"], data["invalid"]),
                                 (162, 32, 12) if task == PADS else (486, 64, 20))
                self.assertEqual((data["rows"], data["known"]), (len(rows), len(known)))
                self.assertEqual(data["vectors"], fingerprint(rows))
                self.assertEqual(data["interpreter"], data["orc"])
                replay = data["interpreter"]
                self.assertEqual(replay["trace"], fingerprint(records))
                self.assertEqual(replay["restored"], len(task.faults))
                self.assertEqual(set(replay["faults"]), set(task.faults))
                for label, (old, new, first, pin, want, got) in task.faults.items():
                    self.assertEqual(records[first-1]["after"][pin], want)
                    self.assertEqual(text.count(old), 1)
                    err = replay["faults"][label]
                    name, line, col, _ = err.split(":", 3)
                    self.assertEqual(name, task.name+".xdl")
                    culprit = text.replace(old, new).splitlines()[int(line)-1]
                    self.assertTrue(culprit.strip().startswith(f"drive {pin} = "))
                    self.assertLess(int(col), len(culprit)+1)
                    self.assertIn(f"E_MISMATCH: sample {first} phase=after signal={pin} "
                                  f"expected={want} actual={got} ", err)
                    self.assertEqual(json.loads(err.split(" inputs=")[1].split(" in ")[0]),
                                     unpack(task.inputs, known[first-1][0]))

    def test_each_output(self):
        for task in TASKS:
            rows = list(task.rows())
            exact = trace(task, rows)
            for version, result in self.report["tasks"][task.name].items():
                old = version == "original"
                self.assertEqual(result["events"], trace(task, rows, "raw") if old else exact)
                self.assertEqual(set(result["hardware"]), {"sv", "v", "rtlil", "gates"})
                for fmt, hw in result["hardware"].items():
                    gates = fmt == "gates"
                    for phase, kind in (("pre", "raw"), ("post", "mapped")):
                        expected = trace(task, rows, "gates" if gates else kind) if old else exact
                        self.assertEqual(hw[phase], expected)

    def test_costs(self):
        for task in TASKS:
            versions = self.report["tasks"][task.name]
            for i, version in enumerate(VERSIONS):
                row = versions[version]
                self.assertEqual(row["max_width"], ((55, 66, 66) if task == PADS else (11, 68, 68))[i])
                self.assertEqual(len(row["definitions"]), ((1, 2, 4) if task == PADS else (1, 3, 5))[i])
                for fmt, hw in row["hardware"].items():
                    detail = hw["structure"]
                    self.assertEqual(set(detail["paths"]), set(task.outputs))
                    counts = detail["cells"]
                    self.assertEqual(hw["cost"], dict(flops=0, combinational=sum(counts.values()),
                                                      depth=max(map(len, detail["paths"].values()))))
                    gates = fmt == "gates"
                    if task == PADS:
                        self.assertEqual(counts["MUX"], (55, 79 if gates else 77, 77)[i])
                        size, depth = (73, 96 if gates else 95, 92)[i], (4, 5, 4)[i]
                    else:
                        size, depth = (48, 54 if gates else 52, 48 if gates else 49)[i], (5, 6, 6)[i]
                        self.assertEqual(len(detail["paths"]["updated"]), depth)
                    self.assertEqual(hw["cost"], dict(flops=0, combinational=size, depth=depth))
