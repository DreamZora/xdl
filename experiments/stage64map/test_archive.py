"""Keep the mapped replay tied to the actual delivery and independent event oracle."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.coverage import decode
from ..stage7d.measure import digest
from ..stage64flow import export, reference
from . import DFF, GATES, HERE, LIBRARIES, TOP, boundary
from .__main__ import save


class Mapped(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = decode((HERE/"results.json").read_bytes())
        cls.mapping = cls.record["mapping"]
        cls.flow = decode((HERE.parent/"stage64flow/results.json").read_bytes())
        cls.sta = decode((HERE.parent/"stage64sta/results.json").read_bytes())

    def test_same_delivery_and_expanded_state(self):
        self.assertEqual(self.mapping["files"], self.sta["artifacts"])
        resources = self.sta["resources"]
        cells = self.mapping["cells"]
        self.assertEqual(cells, {**resources["cells"], "$scopeinfo": 2})
        self.assertEqual(cells[DFF], 14)
        self.assertEqual(sum(n for k, n in cells.items() if k in GATES), 41)
        aliases = self.mapping["aliases"]
        self.assertEqual({v[0]["signal"]: k for k, v in resources["aliases"].items()}, aliases)
        links = self.mapping["links"]
        self.assertEqual(len(links), 22)
        for reg, clock in resources["registers"].items():
            self.assertIn([clock, reg+".CLK"], links)
        for i in range(2):
            reg = aliases[f"{TOP}.queue.count[{i}]"]
            self.assertIn([reg+".Q", f"queued[{i}]"], links)
            self.assertEqual(resources["sync_controls"][reg], "tx_rst")

    def test_no_implicit_storage_or_missing_model(self):
        for key, extra in (("memories", {"data": {}}), ("cells", {"data": {"type": "unknown_ram"}})):
            scopes = {name: dict(type="$scopeinfo", connections={}) for name in ("queue", "link")}
            module = dict(cells=scopes, memories={})
            module[key].update(extra)
            with self.assertRaisesRegex(ValueError, "unexpected or unmodeled cell"):
                boundary(module, dict(cells={} if key == "memories" else {"unknown_ram": 1}))
        denied = self.record["rejected"]
        self.assertIn(DFF, denied["missing"])
        self.assertEqual(denied["receipt"], "receipt does not match artifacts")
        self.assertEqual(denied["model"], "model mismatch: model.v")

    def test_bound_events_and_models(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            events, stats = reference()
            export(work, events)
            self.assertEqual(digest(work/"vectors.jsonl"), self.flow["vectors_sha256"])
            self.assertEqual(self.record["template"], self.flow["contract_sha256"])
            self.assertEqual(digest(work/"contract.json"), self.record["template"])
            base = decode((work/"contract.json").read_bytes())
            self.assertEqual(base["warmup"], 0)
            self.assertEqual(self.record["libraries"], LIBRARIES)
            self.assertEqual(set(self.record["views"]), set(LIBRARIES))
            for view in self.record["views"].values():
                plan = dict(base, model=view["model"], cells=self.mapping["cells"], links=self.mapping["links"])
                self.assertEqual(view["inputs"], dict(vectors=self.flow["vectors_sha256"],
                                                      netlist=self.mapping["files"]["cells.json"],
                                                      contract=digest(save(work/"full.json", plan))))
                self.assertEqual(view["checked"], len(events))
                self.assertEqual(view["clocks"], {k+"_clk": dict(edge="rising", checked=stats[k+"_edges"])
                                                  for k in ("tx", "rx")})
                self.assertEqual(view["pins"], dict(checked=22, status="passed", mismatches=[]))
                self.assertEqual((view["status"], view["timing"], view["binding"]), ("passed", "not_run", "checked"))

    def test_faults_change_only_the_netlist(self):
        good = next(iter(self.record["views"].values()))["inputs"]
        for name, event, expected, actual, count, links in (
                ("clock", 2, "00", "0x", 11347, 1),
                ("bit_order", 10, "01", "10", 2492, 2),
                ("clear", 10, "01", "00", 180, 0)):
            row = self.record["faults"][name]
            self.assertEqual(row["first"], dict(port="queued", event=event, expected=expected, actual=actual))
            self.assertEqual(row["mismatches"], count)
            self.assertEqual(len(row["pins"]["mismatches"]), links)
            self.assertEqual(row["pins"]["status"], "failed" if links else "passed")
            self.assertNotEqual(row["inputs"]["netlist"], good["netlist"])
            self.assertEqual(dict(row["inputs"], netlist=good["netlist"]), good)

    def test_reset_parity_after_drain(self):
        logical = decode((HERE.parent/"stage64flow/reset.json").read_bytes())["trials"]
        physical = decode((HERE/"reset.json").read_bytes())
        self.assertEqual(set(physical), set(logical))
        self.assertEqual(sum(item["events"] for item in physical.values()), 486)
        for key, row in physical.items():
            for field in ("events", "sha256", "phantom_delivery"):
                self.assertEqual(row[field], logical[key][field])
            if key in ("tx-1.jsonl", "rx-1.jsonl"):
                self.assertEqual(row["first"], dict(event=41, port="pending", expected="0", actual="1"))
                self.assertEqual(row["first"]["event"], logical[key]["phantom_pending"])
                self.assertEqual((row["phantom_delivery"], row["mismatches"]), (44, 26))
            else:
                self.assertEqual((row["first"], row["phantom_delivery"], row["mismatches"]), (None, None, 0))
