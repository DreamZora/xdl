import io
import unittest

from ..stage7d.measure import verify
from ..stage7d.orc_feedback import exchange
from ..stage74probe.verify import KEYS
from . import TOOLS, expect, order
from .report import metrics, summarize


class Contract(unittest.TestCase):
    def test_trace(self):
        wanted = expect(['{"expect":{"a":0}}'], False)
        changed = wanted.replace(b"interpreter", b"orc")
        for bad in [changed, wanted + wanted, wanted.splitlines(keepends=True)[0],
                    wanted.replace(b'"a":0', b'"a":1')]:
            with self.assertRaises(ValueError):
                verify("rust", bad, b"", wanted, 1)

    def test_reuse(self):
        reply = (b'{"version":1,"ok":true,"plan_reused":false,"rebuilt":["X"],"reused":[],'
                 b'"trace":[]}\n')
        process = type("Session", (), dict(stdin=io.BytesIO(), stdout=io.BytesIO(reply)))
        with self.assertRaises(ValueError):
            exchange(process, b"{}\n", b"[]}" + b"\n", True)

    def test_schedule(self):
        item = {k+"_"+s: 10 for k in TOOLS for s in ("ns", "kib")}
        item.update({k: 5 for k in KEYS}, build_ns=50)
        records = [dict(round=i, label=l, values=item) for i in range(1, 8) for l in order(0, i)]
        case = dict(samples=records, input=dict(rows=100))
        stats = summarize(case, 7, 0, True)
        self.assertEqual(stats["four_checked_ns"]["test"], [60, 60])
        self.assertEqual(stats["dual_checked_ns"]["base"], [40, 40])
        self.assertEqual(stats["four_ns"]["noise_pct"], 0)
        self.assertEqual(len({tuple(order(0, i)) for i in range(1, 7)}), 6)
        records.pop()
        with self.assertRaises(ValueError):
            summarize(case, 7, 0, True)
        for field in ("cli_kib", "session_ns", "probe_ns", "graph_ns"):
            with self.assertRaises(ValueError):
                metrics(dict(item, **{field: 0}), 100)
