from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from xumi_tools.records import Catalog
from xumi_tools.records.connect import Plan
from . import HERE


class Connections(TestCase):
    def setUp(self):
        self.catalog = Catalog(HERE / "records.json")
        self.plan = json.loads((HERE / "RoundRobinTx.json").read_text())

    def test_view_reuse_and_direction(self):
        wires = Plan(self.catalog, HERE / "RoundRobinTx.json").wires
        self.assertEqual(len(wires), 9)
        self.assertEqual(wires["grant.valid_a"].source, "a.valid_out")
        self.assertEqual(wires["grant.valid_b"].source, "b.valid_out")
        self.assertEqual(wires["a.ready_out"].source, "grant.take_a")
        self.assertEqual(wires["b.ready_out"].source, "grant.take_b")
        self.assertEqual(wires["grant.sink_ready"].direction, "reverse")

    def test_bad_plans(self):
        def mutate(key, value):
            changed = deepcopy(self.plan)
            changed["views"]["Queue"][key] = value
            return changed

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            for reason, changed in (
                ("must be on", mutate("side", "right")),
                ("missing or extra", mutate("pins", {})),
                ("aliased pins", mutate("pins", dict(data="a", ready="b", valid="b"))),
                ("duplicate driver", dict(self.plan, links=self.plan["links"] * 2)),
                ("bad endpoint", dict(self.plan, links=[["a.X", "grant.GrantA"]])),
                ("conflicting definitions", dict(self.plan, links=[
                    ["a.Queue", "grant.GrantA"], ["a.Offer", "uart.Sink"]])),
                ("expected pin names", mutate("pins", dict(data="a", ready="b", valid="c.d"))),
            ):
                path.write_text(json.dumps(changed))
                with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, reason):
                    Plan(self.catalog, path)

    def test_missing_duplicate_or_unused_slot(self):
        plan = Plan(self.catalog, HERE / "Mac2.json")
        for invalid in ("", "{{second}} {{second}}", "{{second}} {{extra}}"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "input slot"):
                plan._render(invalid)
