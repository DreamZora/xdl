import gzip
import unittest

from .audit import RELEASE, historical, review
from .check import flip, image, validate
from .oracle import HERE, REHEARSAL, RELEASE_INPUTS, sources, trace


class System(unittest.TestCase):
    def test_rehearsal(self):
        item = historical()
        self.assertEqual(item["coverage"]["counts"], dict(
            enable_io=8, instruction=52, request=76, response=76, retire=50, store=12))
        self.assertEqual(item["coverage"]["write_lanes"], {"2": 2, "12": 2, "15": 8})
        self.assertEqual(item["coverage"]["stopped"], [6, 119])

    def test_release_reuses_exact_rehearsal_inputs(self):
        self.assertEqual(sources(REHEARSAL), sources(RELEASE_INPUTS))

    def test_physical_bit_and_site(self):
        sites = ["8 19", "8 17"]
        text = "".join(f".ram_data {s}\n" + "\n".join(image(i))+"\n" for i, s in enumerate(sites))
        bad = flip(text, sites, False)
        self.assertNotEqual(bad, text)
        self.assertEqual(flip(bad, sites, True), text)
        with self.assertRaisesRegex(ValueError, "RAM contents"):
            flip(text, sites[::-1], False)

    def test_full_trace_and_fault(self):
        nominal = gzip.decompress((HERE / "nominal.trace.gz").read_bytes()).decode()
        fault = gzip.decompress((HERE / "bad.trace.gz").read_bytes()).decode()
        self.assertEqual(len(trace()), 623)
        with self.assertRaisesRegex(ValueError, "37 S payload"):
            validate(fault)
        with self.assertRaisesRegex(ValueError, "truncated"):
            validate(nominal[50:])
        with self.assertRaisesRegex(ValueError, "37 S payload"):
            validate(nominal.replace("609ba7d4", "609ba7dX", 1))

    def test_wrong_identity_incomplete_run_and_silent_fallback(self):
        sample = historical()
        with self.assertRaisesRegex(ValueError, "wrong release"):
            review(sample, sample["compiler"]["sha256"])
        sample["compiler"] = dict(sha256="1"*64, version="xdl 1.0.1")
        with self.assertRaisesRegex(ValueError, "wrong release"):
            review(sample, sample["compiler"]["sha256"])
        sample["compiler"] = dict(sha256=RELEASE, version="xdl 1.0.1")
        for field, value in (("sources", {}), ("traces", {}), ("database", "0"*64), ("nocarry", False),
                             ("coverage", dict(sample["coverage"], cycles=311))):
            with self.subTest(field), self.assertRaisesRegex(ValueError, "changed"):
                review(dict(sample, **{field: value}), RELEASE)
