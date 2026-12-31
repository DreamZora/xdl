"""Check the scope of the archived claims without needing a toolchain or PDK."""

from decimal import Decimal
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from xumi_tools.timing import LIBRARIES, REGISTER, TYPICAL, opensta
from . import FORMATS, HERE, IMPLEMENTATIONS, WIDTHS, oracle, pairs, source, vectors
from .__main__ import compare_setup
from .measure import GENERIC, MAPPING, READ


def digest(text):
    return sha256(text.encode()).hexdigest()


class Evidence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((HERE/"report.json").read_bytes())
        cls.main = {(r["name"], r["width"], r["fmt"]): r for r in cls.data["rows"]}

    def test_scope_and_inputs(self):
        self.assertEqual(self.data["format"], "xdl-stage30c-v1")
        self.assertEqual(len(self.data["rows"]), 12)
        self.assertEqual(set(self.main), set(product(IMPLEMENTATIONS, WIDTHS, FORMATS)))
        self.assertEqual(self.data["tools"]["xumi"]["sha256"],
                         "5315edc05682046c7e0fa53432965024610356db9756113dd5bdf9e88c9e3bdb")
        for (name, width, fmt), row in self.main.items():
            files = row["sha256"]
            self.assertEqual(files["XFirstOne.xdl"], digest(source(name, width)))
            for file in ("Probe.xdl", "probe.xdlt", "bench.sv"):
                self.assertEqual(files[file], digest((HERE/file).read_text()))
            self.assertEqual(files["generic.ys"], digest(GENERIC))
            self.assertEqual(files["map.ys"], digest(MAPPING))
            self.assertEqual(files["design.sdc"], self.main["original", width, "rtlil"]["sha256"]["design.sdc"])
            self.assertEqual(set(row["views"]), set(LIBRARIES))
            self.assertEqual(row["vectors"], {32: 594, 65: 2211}[width])
            # Different oracle from the driver's bit scan.
            stimulus = list(vectors(width))
            expected = "".join(f"{v:x} {v & -v:x} {int(v != 0)} {int(v.bit_count() > 1)}\n" for v in stimulus)
            self.assertEqual(files["vectors.txt"], digest(expected))
            self.assertEqual(len(stimulus), row["vectors"])
            for value in stimulus:
                self.assertEqual(oracle(value, width), (value & -value, value != 0, value.bit_count() > 1))
            if width == 32 and fmt == "gates":
                self.assertEqual(row["cut"]["missing"], 2)
                self.assertTrue(row["cut"]["diagnostic"].startswith("E_COVERAGE:"))
            else:
                self.assertIsNone(row["cut"])

    def test_resources_and_checks(self):
        for row in self.data["rows"]+self.data["observed"]:
            width = row["width"]
            self.assertEqual(row["model"], LIBRARIES)
            endpoints = set(pairs(width))
            self.assertEqual(len(endpoints), {32: 658, 65: 2407}[width])
            for key in ("generic", "mapped"):
                resources = row[key]
                self.assertEqual(resources["flops"], 2*width+2)
                self.assertEqual(sum(resources["histogram"].values()), resources["comb_cells"]+2*width+2)
                self.assertGreater(resources["comb_levels"], 0)
            self.assertEqual(row["mapped"]["histogram"][REGISTER["cell"]], 2*width+2)
            self.assertGreater(Decimal(row["mapped"]["area"]), Decimal(row["mapped"]["state_area"]))
            for view in row["views"].values():
                self.assertRegex(view["table_sha256"], r"^[a-f0-9]{64}$")
                self.assertEqual(view["observed"], 2*len(endpoints))
                self.assertEqual(view["min"]["violations"], 0)
                for mode, sign in (("max", 1), ("min", -1)):
                    point = view[mode]
                    self.assertIn((point["start"], point["end"]), endpoints)
                    slack = Decimal(point["slack_ns"])*10**6
                    self.assertLessEqual(abs(slack-sign*(point["required_fs"]-point["arrival_fs"])), 2)
                    self.assertEqual(slack < 0, point["violations"] > 0)
                    self.assertLessEqual(point["violations"], len(endpoints))

    def test_nonuniform_changes(self):
        for width, fmt, corner in product(WIDTHS, FORMATS, LIBRARIES):
            def setup(name):
                view = self.main[name, width, fmt]["views"][corner]
                if name != "original":
                    counts = view["setup_vs_original"]
                    self.assertEqual(sum(counts.values()), width*(width+1)//2+2*width)
                    self.assertGreater(counts["regressed"], 0)
                return Decimal(view["max"]["slack_ns"])
            self.assertGreater(setup("tree"), setup("original"))
            self.assertEqual(setup("prefix") > setup("original"), width == 65)

    def test_critical_paths(self):
        paths = (HERE/"critical.txt").read_text()
        clock = SimpleNamespace(clock="clk", waveform=("2", "0", "1"))
        self.assertEqual(paths.count("\nCHECK "), 6)
        for prefix, rows in (("", self.data["rows"]), ("observe-", self.data["observed"])):
            for row in rows:
                if (row["width"], row["fmt"]) != (65, "rtlil"):
                    continue
                label = prefix+row["name"]+"-65-rtlil"
                block = ("\n"+paths).split("\n"+label+"\nCHECK ")[1]
                header, _, path = block.partition("\n")
                start, end, mode = header.split()
                path = path[:path.index("\n", path.index("   slack ("))+1]
                point = opensta.observation(path, start, end, mode, clock, archived=True)
                self.assertEqual(mode, "max")
                for key in ("arrival_fs", "required_fs", "slack_ns"):
                    self.assertEqual(point[key], row["views"][TYPICAL][mode][key])

    def test_same_input_observation(self):
        self.assertEqual([r["name"] for r in self.data["observed"]], list(IMPLEMENTATIONS))
        for row in self.data["observed"]:
            main = self.main[row["name"], 65, "rtlil"]
            self.assertEqual((row["width"], row["fmt"]), (65, "rtlil"))
            self.assertEqual(set(row["views"]), {TYPICAL})
            self.assertEqual(row["generic"], main["generic"])
            for key, value in main["sha256"].items():
                if key not in ("map.ys", "mapped.v"):
                    self.assertEqual(row["sha256"][key], value)
            script = MAPPING.replace(READ, READ+"write_json raw.json\n", 1)
            self.assertEqual(row["sha256"]["map.ys"], digest(script))
            for key in ("mapped", "views"):
                a, b = main[key], row[key]
                if key == "views":
                    a, b = a[TYPICAL]["table_sha256"], b[TYPICAL]["table_sha256"]
                self.assertEqual(a == b, row["name"] == "prefix")

    def test_duplicate_replacing_real_pair(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            header = "start\tend\tmode\tslack_ns\n"
            lines = [f"{a}\t{b}\tmax\t1\n" for a, b in pairs(2) if a.startswith("entry[")]
            for impl in ("original", "tree"):
                path = root / f"{impl}-2-rtlil"
                path.mkdir()
                (path/"test.tsv").write_text(header+"".join(lines))
            self.assertEqual(compare_setup(root, "tree", 2, "rtlil", "test")["unchanged"], 7)
            lines[0] = lines[1]
            (path/"test.tsv").write_text(header+"".join(lines))
            with self.assertRaisesRegex(ValueError, "E_SUPPORT"):
                compare_setup(root, "tree", 2, "rtlil", "test")
