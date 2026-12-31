"""Cross-check released evidence and rebuild the independent model without external tools."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ...n4a import layout as image
from ...stage7d.measure import digest
from . import FLAGS, PARK, project, single, stimulus, vectors
from .__main__ import CASES

HERE = Path(__file__).resolve().parent


def read(name):
    return json.loads((HERE/(name+".json")).read_text())


class MultiSystem(unittest.TestCase):
    def test_reference(self):
        trace, final = single()
        self.assertEqual((len(trace), len(final), trace[-1]), (6937, 1024, PARK))
        self.assertEqual(b"".join(v.to_bytes(4, "little") for v in final), image.expected())
        bits = {name: [(word >> (60-i)) & 1 for word in trace] for i, name in enumerate(FLAGS)}
        for key, count in dict(retire=899, start=2, grant_dma=602, store=350, error=0).items():
            self.assertEqual(sum(bits[key]), count)
        self.assertEqual(sum(c & d for c, d in zip(bits["c_req"], bits["d_req"])), 22)
        self.assertEqual(sum(w & d for w, d in zip(bits["wr_fire"], bits["grant_dma"])), 438)

    def test_fingerprint(self):
        results = read("results")
        self.assertEqual(set(map(int, results["cases"])), set(CASES))
        for n in CASES:
            item = results["cases"][str(n)]
            stats, costs = item["stats"], item["costs"]
            with TemporaryDirectory() as temp:
                w = Path(temp)
                project(w, n, archived=True)
                files = {p.name: digest(p) for p in w.glob("*.xdl")}
                self.assertEqual(sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(), item["source_sha256"])
                self.assertEqual(item["images"], {"CODE": digest(w/"code.hex"), "DATA": digest(w/"data.hex")})
                limit = None if n in (2, 16) else n+6 if n <= 88 else 4
                self.assertEqual(stimulus(w, n, limit), costs["interpreter"]["input"])
            banks = (n+15)//16
            self.assertEqual(stats["children"], 65*n+banks)
            self.assertEqual(stats["records"], 11830*n+9*banks+4)
            self.assertEqual(stats["clock_bindings"], 43*n+banks)
            self.assertEqual((stats["registers"], stats["memory_bits"]), (5091*n, 51096*n))
            self.assertEqual(item["flattened"], n <= 1007)
            self.assertEqual(costs["interpreter"]["status"], "pass" if n <= 88 else "guard")
            for name, limit, code in (("timing", 1007, "E_LIMIT"), ("interpreter", 88, "E_TARGET")):
                self.assertEqual(code in costs[name].get("diagnostic", ""), n > limit)
            for fmt in ("ir", "v", "sv", "rtlil", "gates", "map"):
                self.assertGreater(costs[fmt]["bytes"], 0)
                self.assertLess(costs[fmt]["peak_kib"], 3 << 20)

    def test_delivery(self):
        results, slots, routes, cycles = map(read, ("results", "slots", "routes", "cycles"))
        self.assertEqual(len({r["compiler"] for r in (results, slots, routes, cycles)}), 1)
        execution, final = single()
        data = "\n".join(map(str, [len(execution), *execution, *final]))+"\n"
        for n in ("2", "16", "1537"):
            sv = results["cases"][n]["costs"]["sv"]["sha256"]
            route = routes["cases"][n]
            self.assertEqual(route["base"]["sv"]["sha256"], sv)
            self.assertEqual(route["base"]["result"], "ok")
            self.assertEqual(route["swap"]["result"], "route 0 slot 2")
            if n != "16":
                item = slots["runs"][n]
                self.assertEqual(item["sv"]["sha256"], sv)
                self.assertEqual(item["tb"], digest(HERE/"slots.cpp"))
                self.assertEqual(item["expected"], sha256(data.encode()).hexdigest())
                self.assertEqual(item["samples"], int(n)*(7960+int(n)))
                self.assertEqual(item["phases"], 2*item["samples"]-int(n))
            if n != "2":
                item = cycles[n]
                self.assertEqual(item["base"], sv)
                self.assertEqual(item["swapped"], route["swap"]["sv"]["sha256"])
                self.assertEqual((item["edits"], item["rebuilt"], item["rejected"]), (1000, 500, 250))
                self.assertEqual(set(map(int, item["memory"])), set(range(0, 1001, 100)))

    def test_boundary(self):
        cycles = read("cycles")
        for key, low, code in (("simulation", 88, "E_TARGET"), ("timing", 1007, "E_LIMIT")):
            a, b, restored = cycles[key]
            self.assertEqual((a["n"], b["n"], restored["n"]), (low, low+1, low))
            self.assertEqual((a["sv"], b["diagnostic"]["code"]), (restored["sv"], code))
        row = list(vectors(16, limit=2))[1]
        event = cycles["16"]["swapped_sim"]["event"]
        self.assertEqual((event["signal"], event["index"], event["phase"]), ("y0", 2, "after"))
        self.assertEqual((event["expected"], event["actual"]), (row["expect"]["y0"], row["expect"]["y1"]))
