"""Offline checks require no HDL compiler, no EDA tools and no prior work tree."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...stage7d.long_session import encode
from ...stage8b.simulation.trace import samples
from ..oracle import corpus
from ..project import stage_sources
from .layer import reference
from . import steps, stimulus
from .resources import shared_bits
from .session import fingerprint


class Edits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = json.loads(Path(__file__).with_name("results.json").read_bytes())
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            stage_sources(folder)
            cls.files = {p.name: p.read_text() for p in folder.glob("*.xdl")}

    def test_workload_and_archive(self):
        measured = self.archive["edits"]
        self.assertEqual(measured["vectors_sha256"], fingerprint(stimulus()))
        self.assertEqual(measured["rounds"], 100)
        self.assertEqual(set(measured["memory_kib"]), {str(i) for i in range(0, 1001, 100)})
        previous = self.files
        links = {"fix_bias": "bias", "fix_bank": "mirror"}
        for label, files, expected in steps(self.files):
            self.assertEqual(sum(v != previous[k] for k, v in files.items()), 1)
            previous = files
            row = measured["steps"][label]
            if isinstance(expected, tuple):
                code, key, word = expected
                self.assertEqual(row["code"], code)
                at = row["primary"]
                self.assertEqual(at["file"], key)
                self.assertEqual(files[key].splitlines()[at["line"]-1]
                                 [at["column"]-1:at["end_column"]-1], word)
            else:
                self.assertEqual(row["rebuilt"], sorted(expected))
                self.assertEqual(row["plan_reused"], not expected)
                key = "base" if label.startswith("undo_") else links.get(label, label)
                snap = self.archive["snapshots"][key]
                self.assertEqual({k: fingerprint(v) for k, v in files.items()}, snap["sources"])
                for fmt in ("v", "sv"):
                    self.assertEqual(row["outputs"][fmt], snap["outputs"][fmt]["sha256"])
            for mode in ("cold", "warm"):
                times = measured["times_ns"][label][mode]
                self.assertEqual(len(times), 100)
                self.assertTrue(all(type(t) is int and t > 0 for t in times))
        self.assertEqual(previous, self.files)

    def test_rollback_and_equivalent_streams(self):
        rows = self.archive["edits"]["steps"]
        for label in ("bias", "bank", "shared"):
            self.assertEqual(rows["undo_" + label]["response_sha256"],
                             rows["undo_shared"]["response_sha256"])
        for key, fix in (("bias", "fix_bias"), ("mirror", "fix_bank")):
            self.assertEqual(rows[key]["response_sha256"], rows[fix]["response_sha256"])
        for name in ("tile_sha256", "trace_sha256"):
            self.assertEqual(rows["shared"][name], rows["mirror"][name])
            self.assertEqual(rows["shared"][name], rows["undo_shared"][name])
            self.assertNotEqual(rows["bias"][name], rows["shared"][name])

    def test_layer_edits(self):
        data = json.loads(Path(__file__).with_name("layer.json").read_bytes())
        self.assertEqual(data["compiler_sha256"], self.archive["compiler_sha256"])
        rows, _ = corpus(quick=True)
        self.assertEqual(data["samples"], len(rows))
        run = data["edits"]
        self.assertEqual(run["rounds"], 21)
        self.assertEqual(run["vectors_sha256"], fingerprint(samples(rows)))
        for key in ("bias", "undo_bias"):
            step = run["steps"][key]
            first = self.archive["edits"]["steps"][key]
            trace, words = reference(rows, key == "bias")
            self.assertEqual(step["trace_sha256"], fingerprint(encode(trace)))
            self.assertEqual(step["layer_sha256"], fingerprint(encode(words)))
            self.assertEqual(step["outputs"], first["outputs"])
            self.assertEqual(step["rebuilt"], first["rebuilt"])
            for mode in ("cold", "warm"):
                times = run["times_ns"][key][mode]
                self.assertEqual(len(times), run["rounds"])
                self.assertTrue(all(t > 0 for t in times))
        self.assertNotEqual(run["steps"]["bias"]["layer_sha256"],
                            run["steps"]["undo_bias"]["layer_sha256"])

    def test_bank_estimate_and_observed_alias(self):
        snap = self.archive["snapshots"]
        for key, count in (("base", 8), ("mirror", 9)):
            inv = snap[key]["inventory"]
            self.assertEqual((inv["children"], inv["register_bits"], inv["memory_bits"]),
                             (44, 2616, 64 * count))
            for target, row in snap[key + "_queue"].items():
                self.assertEqual(row["raw_banks"], 0 if target == "gates" else count)
                self.assertEqual(row["raw_flops"] + 64 * row["raw_banks"], 14 + count*64)
                if key == "mirror":
                    self.assertEqual(row["shared_bits"], 64)
                    self.assertEqual(row["mapped_flops"], snap["base_queue"][target]["mapped_flops"])

    def test_equal_sizes_do_not_establish_sharing(self):
        wires = {}
        design = dict(netnames=wires, cells={i: dict(type="$_DFFE_PP_", connections=dict(Q=[i]))
                                           for i in range(128)})
        self.assertIsNone(shared_bits(design, False))
        for slot in range(2):
            for bank, start in (("act0", 0), ("mirror", 64)):
                wires[f"{bank}[{slot}]"] = dict(bits=list(range(start+slot*32, start+slot*32+32)))
        self.assertEqual(shared_bits(design, False), 0)
        wires["mirror[1]"] = wires["act0[1]"]
        self.assertEqual(shared_bits(design, False), 32)
