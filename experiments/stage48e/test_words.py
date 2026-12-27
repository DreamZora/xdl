"""Recompute inputs, boundary behavior and coverage without a compiler."""
from hashlib import sha256
import json
from unittest import TestCase

from ..stage6a.oracle import vectors_text
from ..stage7d.measure import digest
from ..syntax.verify_rtl import ROOT
from . import cases, dispatch, rotations, windows
from .runner import FAULTS, FORMATS, HERE, LIB, MEMBERS, jobs


class Words(TestCase):
    def test_invalid_positions_and_complete_replacement(self):
        for w, n, k in ((1, 1, 1), (3, 1, 2), (17, 5, 129), (65, 65, 7)):
            for inp, out in windows(w, n, k).vectors:
                x, pos = inp["data_in"], inp["offset"]
                if pos <= w - n:
                    mask = (1 << n)-1
                    self.assertEqual(out["extracted"], (x >> pos) & mask)
                    self.assertEqual(out["updated"], (x & ~(mask << pos)) | (inp["replacement"] << pos))
                    self.assertEqual(out["valid"], 1)
                else:
                    self.assertEqual(out, dict(valid=0, extracted=0, updated=x))

    def test_rotate_and_inverse_at_full_distance(self):
        for w, k in ((1, 1), (3, 2), (64, 6), (17, 129)):
            for inp, out in rotations(w, k).vectors:
                n, x = inp["amount"], inp["data_in"]
                if n >= w:
                    self.assertEqual(out, dict(valid=0, left=x, right=x))
                else:
                    self.assertEqual(out["valid"], 1)
                    for v, s in ((out["left"], w-n), (out["right"], n)):
                        self.assertEqual(((x << w | x) >> s) & (2**w-1), v)

    def test_dispatch_uses_pre_edge_grant(self):
        for w in (17, 65):
            saved = 0
            for pins, after, before in dispatch(w).vectors:
                self.assertEqual(before["pending"], saved)
                if pins["rst"]:
                    saved = 0
                elif pins["hold"]:
                    self.assertEqual(before["grant"], 0)
                else:
                    if pins["patch"] and pins["slot"] < w:
                        saved = (saved & ~(1 << pins["slot"])) | (pins["request"] << pins["slot"])
                    self.assertEqual(before["grant"] & ~saved, 0)
                    saved &= ~before["grant"]
                self.assertEqual(after["pending"], saved)

    def test_inputs_sources_and_hardware(self):
        saved = json.loads((HERE/"results.json").read_bytes())
        rows = saved["cases"]
        self.assertEqual(len(saved["errors"]), 4)
        for error in saved["errors"].values():
            self.assertIn("E_CONSTRAINT", error)
        self.assertEqual(len(list(cases())), 37)
        self.assertEqual(sum(len(c.vectors) for c in cases()), 7935)
        self.assertEqual(set(rows), {c.key+"/"+v for c, v in jobs()})
        for case, tag in jobs():
            key = case.key+"/"+tag
            row = rows[key]
            self.assertEqual(row["samples"], len(case.vectors))
            self.assertEqual(row["vectors"], sha256(vectors_text(case).encode()).hexdigest())
            self.assertEqual(set(row["outputs"]), set(FORMATS))
            self.assertEqual(set(row["cost"]), set(FORMATS))
            if tag in FAULTS:
                self.assertEqual(row["first"], list(FAULTS[tag][-1]))
                self.assertEqual(row["engines"]["interpreter"], "detected")
                continue
            self.assertIsNone(row["first"])
            if tag == "prior":
                paths = [ROOT/"stdlib/std/XShift.xdl"]
            elif tag == "explicit":
                paths = [HERE/"explicit"/(case.name+".xdl")]
            elif case.name in MEMBERS:
                paths = [LIB.parent/(case.name+".xdl")]
            else:
                paths = [HERE/(case.name+".xdl"), LIB, *(LIB.parent/(n+".xdl") for n in MEMBERS)]
            self.assertEqual(row["files"], {f.name: digest(f) for f in paths})
            self.assertEqual(row["engines"]["interpreter"], "passed")
            self.assertTrue(all(c["flops"] == case.state_bits for c in row["cost"].values()))
            too_wide = max(case.inputs.values()) > 128 or (tag == "explicit" and case.params["W"] == 65)
            if too_wide:
                self.assertIn("E_TARGET: LLVM ORC supports values up to 128 bits", row["engines"]["orc"])
            else:
                self.assertEqual(row["engines"]["orc"], "passed")

    def test_costs_and_timing_probe(self):
        data = json.loads((HERE/"results.json").read_bytes())["cases"]
        for w in (1, 3, 17, 64):
            stem = f"XWideShift_W{w}_K{w.bit_length()}"
            self.assertEqual(data[stem+"/library"]["cost"], data[stem+"/prior"]["cost"])
        probe = json.loads((HERE/"aliases.json").read_bytes())
        self.assertEqual(probe["logic"], data["CircularMeter_W65_N9/library"]["cost"]["sv"])
        self.assertEqual([(m["count"], m["names"], m["status"]) for m in probe["measurements"]],
                         [(8, "packed", "passed"), (8, "split", "passed"),
                          (771, "packed", "timeout"), (771, "split", "passed")])
