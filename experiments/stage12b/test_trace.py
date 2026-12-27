import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from experiments.round4.repair import HERE
from xdl_tools.trace import Graph, mismatch, word


COMPILER = Path(os.environ.get("XDL", "target/release/xdl")).resolve()
PAIR = [HERE/"sources"/(k + ".xdl") for k in ("Pair", "Slot", "Join")]


def emit(sources, kind="ir"):
    top, *libs = sources
    cmd = [COMPILER, top, *(x for file in libs for x in ("--lib", file)), "--emit", kind]
    return json.loads(subprocess.check_output(cmd, timeout=30))


def bits(result, path, sample, phase):
    return sum(int(r["bits"], 16) for r in result["rows"]
               if (r["path"], r["sample"], r["phase"]) == (path, sample, phase))


class Values(unittest.TestCase):
    def test_unknown(self):
        self.assertEqual(word("0bx1x0", 4), dict(value=4, known=5))
        for value in (None, 16, -1, "0bx", True, dict(value=8, known=7)):
            with self.subTest(value=value), self.assertRaises(ValueError):
                word(value, 4)

    def test_mismatch(self):
        msg = json.loads((HERE/"answers/bus-plain/session.json").read_text())["feedback"]
        self.assertEqual(mismatch(msg), dict(path="offer", phase="after", sample=3,
                                            expected=1, actual=0))
        with self.assertRaises(ValueError):
            mismatch(msg.replace("actual=0", "actual=null"))


@unittest.skipUnless(COMPILER.is_file(), "build target/release/xdl or set XDL")
class ActualIR(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pair = Graph(emit(PAIR), emit(PAIR, "netmap"))
        cls.adder = Graph(emit(["examples/adder/next.xdl"]))

    def test_parent_and_sibling(self):
        r = self.pair.trace("offer", 3, history=0)
        for name in ("Pair.aw.valid", "Pair.w.valid", "Pair.merge.a_ok", "Pair.sink_ready"):
            self.assertEqual(bits(r, name, 3, "after"), 1)
        self.assertEqual(bits(r, "Pair.addr_valid", 3, "before"), 1)
        self.assertEqual(bits(r, "Pair.rst", 3, "before"), 1)
        self.assertEqual(bits(r, "Pair.addr_valid", 3, "after"), 0)
        self.assertEqual(bits(r, "Pair.addr_in", 3, "before"), 0)
        port = next(row for row in r["rows"] if row["path"] == "Pair.merge.a_ok")
        self.assertEqual(port["driver"]["line"], 9)
        self.assertEqual(port["driver"]["kind"], "connect")
        self.assertEqual(port["gates"]["name"], "a_ok")
        self.assertEqual(r["stopped"], ["history"])

    def test_forward_old_value(self):
        r = self.pair.trace("addr_in", 3, "before", direction="downstream", bit=4, limit=256)
        self.assertEqual(bits(r, "Pair.aw.data", 3, "after"), 16)
        self.assertEqual(bits(r, "Pair.addr_out", 3, "after"), 16)
        self.assertEqual(bits(r, "Pair.addr_out", 4, "before"), 16)
        self.assertEqual(bits(r, "Pair.addr_out", 3, "before"), 0)
        self.assertFalse(any(row["path"].startswith("Pair.w.") for row in r["rows"]))
        reverse = self.pair.trace("addr_out", 4, "before", bit=4, limit=256)
        self.assertEqual(bits(reverse, "Pair.addr_in", 3, "before"), 16)
        self.assertEqual(bits(reverse, "Pair.addr_in", 4, "before"), 0)
        for row in reverse["rows"]:
            if row.get("state") == "old":
                self.assertNotIn("driver", row)

    def test_carry_selection_and_inverse(self):
        r = self.adder.trace("sum_out", 1, bit=3)
        for pin in ("a", "b"):
            self.assertEqual(bits(r, f"Adder.{pin}", 1, "after"), 15)
        self.assertEqual(bits(r, "Adder.cin", 1, "after"), 1)
        r = self.adder.trace("a", 1, bit=4, direction="downstream")
        self.assertEqual(bits(r, "Adder.sum_out", 1, "after"), 0xf0)
        self.assertEqual(bits(r, "Adder.carry", 1, "after"), 1)

    def test_cat_and_slice(self):
        g = Graph(emit(["examples/fft/Fft4.xdl", "examples/fft/Butterfly8.xdl",
                        "examples/fft/Narrow8.xdl"]))
        r = g.trace("spectrum", 3, bit=18, history=0, limit=1024)
        self.assertEqual(bits(r, "Fft4.y1", 3, "before"), 4)
        self.assertEqual(bits(r, "Fft4.rr.plus", 3, "before"), 4)
        self.assertEqual(bits(r, "Fft4.y0", 3, "before"), 0)
        r = g.trace("Fft4.orr.b", 3, bit=2)
        self.assertEqual(bits(r, "Fft4.in_frame", 3, "after"), 1 << 50)
        r = g.trace("in_frame", 3, bit=50, direction="downstream")
        self.assertEqual(bits(r, "Fft4.orr.b", 3, "after"), 4)
        self.assertEqual(bits(r, "Fft4.orr.a", 3, "after"), 0)

    def test_ram_unknown_and_storage_boundary(self):
        path = "examples/storage/ram.xdl"
        data = "".join(json.dumps(dict(inputs=dict(clk=clk, rst=rst, re=re, we=we, raddr=0,
                                                   waddr=0, wdata=255, mask=85)))+"\n"
                       for rst, we, re in [(1, 0, 0), (0, 1, 0), (0, 0, 1)] for clk in (0, 1))

        def sample(*options):
            result = subprocess.check_output([COMPILER, path, "--events", "-", *options],
                                             text=True, input=data, timeout=30).splitlines()
            self.assertEqual(json.loads(result[-1])["events"], 6)
            return json.loads(result[5])["after"]["q"]

        self.assertIsNone(sample())
        got = sample("--known-bits")
        self.assertEqual(got, dict(value=85, known=85))
        g = Graph(emit([path]), emit([path], "netmap"))
        r = g.trace("q", 3, expected=255, actual=got)
        self.assertEqual(r["query"]["known_diff"], "0xaa")
        self.assertEqual(r["query"]["data_diff"], "0x0")
        self.assertEqual(r["rows"][-1]["boundary"]["mode"], "read_old")
        self.assertEqual(r["stopped"], ["memory"])

    def test_limits_and_errors(self):
        r = self.pair.trace("offer", 3, limit=2)
        self.assertEqual(len(r["rows"]), 2)
        self.assertEqual(r["stopped"], ["limit"])
        for opts in [dict(bit=-1), dict(bit=1), dict(history=33), dict(limit=4097),
                     dict(edge="falling"), dict(expected=0, actual=0), dict(expected=1)]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                self.pair.trace("offer", 1, **opts)
        with self.assertRaises(ValueError):
            self.pair.trace("Pair.other.offer", 3)
        with self.assertRaises(ValueError):
            self.adder.trace("carry", 1, "before")
        with self.assertRaises(ValueError):
            self.adder.trace("sum_out", 1, expected=1, actual=3, bit=0)

    def test_nonsynchronous_edges(self):
        for name in ("level", "both", "low", "phases"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Graph(emit([f"examples/clocks/{name}.xdl"]))
        g = Graph(emit(["examples/clocks/falling.xdl"]))
        r = g.trace("q", 3, edge="falling")
        self.assertEqual(bits(r, "EdgeSample.d", 3, "before"), 1)
        self.assertFalse(r["rows"][1]["reset"]["active_high"])

    def test_bad_map(self):
        ir, netmap = emit(PAIR), emit(PAIR, "netmap")
        netmap["definitions"]["Pair"]["instances"]["merge"]["pins"]["a_ok"]["references"] = ["w.full"]
        with self.assertRaisesRegex(ValueError, "Pair.merge.a_ok"):
            Graph(ir, netmap)

    def test_cli(self):
        with TemporaryDirectory() as tmp:
            ir, err = Path(tmp)/"ir.json", Path(tmp)/"err.txt"
            ir.write_text(json.dumps(emit(PAIR)))
            err.write_text(json.loads((HERE/"answers/bus-plain/session.json").read_text())["feedback"])
            cmd = ["python3", "-m", "xdl_tools.trace", ir, "--mismatch", err, "--json"]
            r = json.loads(subprocess.check_output(cmd, timeout=30))
            self.assertEqual(r["query"]["path"], "Pair.offer")
            self.assertEqual(r["query"]["data_diff"], "0x1")
            p = subprocess.run([*cmd, "--sample", "1"], capture_output=True, timeout=30)
            self.assertEqual(p.returncode, 2)
            self.assertFalse(p.stdout)
