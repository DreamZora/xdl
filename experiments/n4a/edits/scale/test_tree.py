import unittest

from . import SIZES, circuit, estimate, layout, stimulus


class Tree(unittest.TestCase):
    def test_cardinality(self):
        for size in (*SIZES, 65536, 65537, 102292, 102293):
            for mixed in (False, True):
                inputs = layout(size, mixed)
                cost = estimate(inputs)
                self.assertEqual(cost["children"], size)
                self.assertEqual(sum(cost["copies"].values()), size+1)
                self.assertEqual(len(cost["copies"]), cost["specializations"])
                self.assertEqual(cost["records"] > 1 << 20, size > 102292)
                if mixed:
                    self.assertEqual(len({w for _, w in inputs}), 16)
                else:
                    self.assertEqual(cost["register_bits"], cost["leaves"]*8)

    def test_first_exchange(self):
        for mixed, index in ((False, 2), (True, 6)):
            shape = layout(100000, mixed)
            rows, _ = stimulus(shape)
            self.assertEqual(set(circuit(shape)), set(circuit(shape, True)))
            peer = "x16" if mixed else "x1"
            first = next(i for i, (p, _, _) in enumerate(rows, 1) if p["x0"] != p[peer])
            self.assertEqual(first, index)


class RecordedRuns(unittest.TestCase):
    def test_physical_counts_and_recovery(self):
        from hashlib import sha256
        import json
        from pathlib import Path
        from ....stage7d.long_session import encode

        root = Path(__file__).parent
        report = json.loads((root/"results.json").read_text())
        cycles = json.loads((root/"cycles.json").read_text())
        self.assertEqual(report["compiler_sha256"], cycles["binary"])
        self.assertEqual(cycles["simulation"]["code"], "E_TARGET")
        self.assertEqual(cycles["timing"]["code"], "E_LIMIT")
        for size in SIZES:
            for mixed in (False, True):
                key = f"{size}/"+("mixed" if mixed else "uniform")
                run = report["projects"][key]
                inputs = layout(size, mixed)
                cost = estimate(inputs)
                for k, v in cost.items():
                    if k != "copies":
                        self.assertEqual(run["counts"][k], v)
                # The archived inventory used the original file suffix, including the names in the digest.
                hashes = {Path(p).with_suffix(".xdl").name: sha256(s.encode()).hexdigest()
                          for p, s in circuit(inputs).items()}
                self.assertEqual(run["source_sha256"], sha256(encode(hashes).encode()).hexdigest())
                digest = sha256(stimulus(inputs)[1].encode()).hexdigest()
                self.assertEqual(run["vectors_sha256"], digest)
                self.assertEqual(run["flattened_map"], size <= 65536)
                self.assertEqual(run["exchange"]["children"], size)
                self.assertEqual(run["exchange"]["sample"], 6 if mixed else 2)
                self.assertNotEqual(run["exchange"]["expected"], run["exchange"]["actual"])
                for style in ("sv", "v", "rtlil", "gates"):
                    self.assertEqual(run["costs"][style]["netlist"]["children"], size)
                self.assertEqual("diagnostic" in run["costs"]["timing"], size > 65536)
                self.assertEqual("diagnostic" in run["costs"]["interpreter"], size > 102292)
                if size >= 100000:
                    edits = cycles["projects"][key]
                    self.assertEqual(edits["counts"], dict(swap=250, repair=250, error=250, undo=250))
                    self.assertEqual(edits["rebuilt"], 500)
                    self.assertEqual(len(edits["memory"]), 11)
