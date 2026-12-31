"""Offline cross-check of the adapter, original ASC and patched timing evidence."""
from decimal import Decimal
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
from unittest import TestCase

from xumi_tools.iceproduct.__main__ import check_period, load
from xumi_tools.iceproduct.timing import DATABASE, Sdf

HERE = Path(__file__).resolve().parent


class Setup(TestCase):
    def test_recorded_routes(self):
        data = json.loads((HERE/"results.json").read_bytes())
        cross = json.loads((HERE/"cross.json").read_bytes())
        earlier = json.loads((HERE.parent/"stage51timing/results.json").read_bytes())["cases"]
        target = (HERE/"product.toml").read_bytes()
        self.assertEqual(set(cross), set(data["cases"]))
        self.assertEqual(len(cross), 30)
        count = 0
        for name, row in data["cases"].items():
            op, key = name.split("/")
            mode, seed = key.split("-")
            self.assertEqual((mode,int(seed)), (row["layout"],row["seed"]))
            self.assertEqual(row["period_ps"], load(target)["period_ps"])
            self.assertEqual(row["target"], sha256(target).hexdigest())
            self.assertEqual(row["database"], DATABASE)
            self.assertEqual(row["source_registers"], 16)
            self.assertEqual(row["output_registers"], 16)
            self.assertEqual(row["native_fmax"], {})
            n = 280 if op == "smul" and mode != "dual" else 204
            count += n
            self.assertEqual((row["pin_pairs"],cross[name]["paths"]), (n,n))
            self.assertEqual(cross[name]["asc"], row["products"]["test.asc"])
            if mode == "auto" and seed == "41":
                self.assertEqual(cross[name]["asc"], earlier[op+"/rtlil/dsp"]["hashes"]["test.asc"])
            p = row["critical"]
            wires = sum(p[k] for k in ("clock_q","into_dsp","from_dsp","setup"))
            self.assertEqual(wires+ceil(Decimal(p["logic"])), p["total_ps"])
            self.assertEqual(wires+int(Decimal(p["logic"])), p["truncated_ps"])
            self.assertEqual(max(row["per_output_ps"]), p["total_ps"])
            self.assertEqual(row["per_output_ps"][p["output"]], p["total_ps"])
            self.assertEqual(max(cross[name]["captures"]), cross[name]["critical_ps"])
            self.assertEqual(len(row["per_output_ps"]), 16)
            for a,b in zip(row["per_output_ps"], cross[name]["captures"], strict=True):
                self.assertIn(a-b, (0,1))
            self.assertEqual(20000-p["total_ps"],row["slack_ps"])
            self.assertEqual(row["slack_ps"] >= 0, mode != "auto")
            self.assertEqual(row["status"], "violated" if mode == "auto" else "met")
        self.assertEqual(count,6880)
        for op in ("umul","smul"):
            for policy in ("cluster","dual"):
                selected = [row for key,row in data["cases"].items() if key.startswith(op+"/"+policy)]
                self.assertEqual({row["seed"] for row in selected}, {1,7,19,41,83})
                self.assertEqual(len({row["products"]["test.asc"] for row in selected}), 5)
                sim = data["simulation"][op+"/"+policy]
                self.assertEqual({row["products"]["net.json"] for row in selected},{sim["sha256"]["net"]})
                self.assertEqual(sim["pairs"],65536)
                for fault,item in sim["faults"].items():
                    invisible = fault == "flip_a_signed" and policy == "cluster"
                    self.assertEqual(item["status"], "unobservable" if invisible else "detected")

    def test_sdf_rejects_unsupported_or_missing_delays(self):
        sample = "(TIMESCALE 1ps)\n(INTERCONNECT a/O b/I0 (1:2:3) (2:3:4))\n"
        self.assertEqual(Sdf(sample).wire("a/O","b/I0"),4)
        for change in (sample.replace("1ps","1ns"), sample.replace("2:3:4","2:5:4"),
                       sample.replace("2:3:4",""),sample+sample.splitlines()[-1]):
            with self.assertRaises(ValueError):
                Sdf(change)
        with self.assertRaisesRegex(ValueError,"missing"):
            Sdf(sample).wire("a/O","b/I1")

    def test_signed_bypass_data_sheet_limit(self):
        check_period(20_000, signed=True)
        check_period(25_000, signed=True)
        with self.assertRaisesRegex(ValueError, "50 MHz"):
            check_period(19_999, signed=True)

    def test_reject_other_target_and_invalid_period(self):
        target = (HERE/"product.toml").read_bytes()
        for bad in (target.replace(b"up5k",b"hx1k"),target.replace(b"20000",b"0")):
            with self.assertRaises(ValueError):
                load(bad)
