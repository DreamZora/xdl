"""Check the independent trace and artifact comparisons without invoking EDA tools."""
from copy import deepcopy
import unittest

from . import HERE, REFERENCE, read, validate, validate_case
from .replay import SESSION, fingerprint, observations, same_artifacts
from ..stage72 import digest


class Checks(unittest.TestCase):
    def test_pre_edge_is_observable(self):
        one = dict(expect={"x": 0})
        two = dict(expect={"x": 1}, before={"x": 0})
        expected = [dict(sample=1, before=None, after={"x": 0}),
                    dict(sample=2, before={"x": 0}, after={"x": 1})]
        prefix = observations([one, two], False, failure=True)
        self.assertEqual(prefix, fingerprint(expected))
        self.assertNotEqual(prefix, observations([one, two], False))
        self.assertNotEqual(prefix, observations([one, two], True, failure=True))
        two["before"]["x"] = False
        self.assertNotEqual(prefix, observations([one, two], False, failure=True))

    def test_event_trace_has_its_own_count_and_footer(self):
        signature = observations([dict(expect={"q": 0})], True)
        self.assertEqual(signature, fingerprint([
            dict(event=1, after={"q": 0}),
            dict(status="ok", engine="interpreter", checked=1, events=1),
        ]))

    def test_required_artifacts(self):
        received = dict.fromkeys(SESSION, "trace")
        received.update(ir={"bits": 1}, map={"line": 1})
        outputs = {name: dict(sha256=digest(b"trace")) for name in SESSION}
        for key in ("ir", "map"):
            outputs[key]["canonical"] = fingerprint(received[key])
        same_artifacts(received, outputs)
        for key in SESSION:
            with self.assertRaisesRegex(ValueError, "differs"):
                same_artifacts(received | {key: "bad"}, outputs)
        del received["map"]
        with self.assertRaisesRegex(ValueError, "missing"):
            same_artifacts(received, outputs)

    def test_reject_lost_prefix_and_stale_repair(self):
        baseline = read(HERE/"results/old.json.gz")
        self.assertEqual(validate(baseline)["r8"]["rows"], 24001)
        reference = read(REFERENCE/"projects.json.gz")["systems"]["cases"]["r8"]
        for step, key, bad in (("first", "plan_reused", True), ("repeat", "trace_sha256", "changed"),
                               ("fault", "trace_sha256", "truncated"), ("repair", "plan_reused", False),
                               ("repair", "artifact_sha256", "stale")):
            with self.subTest(step=step, key=key):
                case = deepcopy(baseline["cases"]["r8"])
                case["steps"][step][key] = bad
                with self.assertRaisesRegex(ValueError, "r8"):
                    validate_case(case, "r8", reference)
