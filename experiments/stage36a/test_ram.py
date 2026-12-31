"""Fast archive and failure checks without an FPGA tool installation."""

import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import audit, oracle


HERE = Path(__file__).resolve().parent
REPORT = json.loads((HERE/"results.json").read_bytes())


def waveform(new=False, flip=False):
    return "".join(f"{i} {phase} {q:016b}\n" for i, phase, _, q in oracle.trace(new, flip)) + "END 5450\n"


class Behavior(unittest.TestCase):
    def test_held_read_mask_and_restart(self):
        rows = list(oracle.samples())
        self.assertEqual(len(rows), 5450)
        self.assertEqual([r[3] for r in rows[1:257]], oracle.image())
        self.assertEqual([r[3] for r in rows[257:262]], [0x5514, 0xcafe, 0xcafe, 0xca68, 0xca68])
        self.assertEqual([r[3] for r in rows[326:331]], [0xf35a, 0, 0, 0x194b, 0x5523])
        retained = {pins["raddr"]: q for name, pins, _, q in rows if name == "retained"}
        self.assertEqual(len(retained), 256)
        self.assertEqual(retained[97], 0xca68)
        self.assertEqual(retained[173], 0x45bc)
        self.assertEqual(len({(x["waddr"], x["mask"]) for n, x, _, _ in rows if n == "walk"}), 4096)
        self.assertEqual({p["raddr"]: q for n, p, _, q in rows if n == "final"},
                         {i: 65535 - oracle.word(i) for i in range(256)})

    def test_wrong_mode_and_wrong_image(self):
        with self.assertRaisesRegex(ValueError, "same 258 S"):
            oracle.check(waveform(new=True))
        with self.assertRaisesRegex(ValueError, "initial 175 S"):
            oracle.check(waveform(flip=True))
        record = oracle.check(waveform(flip=True), flip=True)
        self.assertEqual(record["differences"], 4)
        self.assertEqual(record["first"]["xor"], 1 << 11)

    def test_corrupt_trace(self):
        clean = waveform()
        for original, bad in (("1 S 0", "1 S x"), ("330 S ", "330 P "),
                              ("330 S 0001100101001011", "330 S 0000000000000000"),
                              ("END 5450", "END 5449"), ("END 5450", "END 5450\nextra")):
            with self.subTest(original=original), self.assertRaises(ValueError):
                oracle.check(clean.replace(original, bad, 1))


class Evidence(unittest.TestCase):
    def test_deployed_archives(self):
        hashes = set()
        for case in ("old", "flip", "bypass"):
            report = REPORT["cases"][case]
            pins = report["decoded"]
            data = gzip.decompress((HERE/f"{case}.bin.gz").read_bytes())
            self.assertEqual(len(data), 32220)
            self.assertEqual(sha256(data).hexdigest(), pins["sha256"]["ram.bin"])
            hashes.add(pins["sha256"]["ram.bin"])
            self.assertEqual(report["site"], pins["site"])
            self.assertEqual(report["mapped"]["SB_RAM40_4K"], 1)
            self.assertEqual(report["routed"]["ICESTORM_RAM"], 1)
            self.assertEqual(report["routed"]["SB_IO"], 68)
            self.assertEqual(report["init_bits"], 4096)
            self.assertGreaterEqual(report["fmax_MHz"]["achieved"], 25)
            for name in ("bench.sv", "stimulus.txt"):
                with TemporaryDirectory() as temp:
                    counts = oracle.prepare(Path(temp), case == "bypass")
                    path = (HERE if name == "bench.sv" else Path(temp))/name
                    self.assertEqual(sha256(path.read_bytes()).hexdigest(), pins["sha256"][name])
                    self.assertEqual(counts["observations"], 10899)
                    self.assertEqual(report["phases"], counts["phases"])
            source = (HERE/"bypass" if case == "bypass" else HERE)/"Ram.xum"
            self.assertEqual(sha256(source.read_bytes()).hexdigest(), report["source_sha256"]["Ram.xum"])
            raw = waveform(case == "bypass", case == "flip")
            self.assertEqual(sha256(raw.encode()).hexdigest(), pins["trace"]["sha256"])
            for layer in ("rtl", "mapped_sim", "routed_sim"):
                self.assertEqual(report[layer], pins["trace"])
        self.assertEqual(len(hashes), 3)

    def test_read_new_control(self):
        native = REPORT["cases"]["new"]
        self.assertEqual(native["mapped_sim"], REPORT["cases"]["bypass"]["rtl"])
        self.assertEqual(native["placement"]["status"], "failed")
        self.assertNotIn("decoded", native)
        self.assertEqual(native["mapped"]["SB_DFFE"], 4096)

    def test_lock_and_physical_change(self):
        raw = (HERE/"data.hex").read_bytes()
        self.assertEqual([int(v, 16) for v in raw.splitlines()], oracle.image())
        lock = json.loads((HERE/"xumi.lock").read_bytes())
        self.assertEqual(lock["images"], dict(DATA=dict(path="data.hex", sha256=sha256(raw).hexdigest())))
        first, second = audit.expected_init(False), audit.expected_init(True)
        self.assertEqual([k for k in first if first[k] != second[k]], ["INIT_A"])
        self.assertEqual(first["INIT_A"] ^ second["INIT_A"], 1 << 221)
        self.assertEqual(first["INIT_0"] & 0xffff, 0x628d)
        self.assertEqual(REPORT["physical_change"], dict(field="INIT_A", bit=221))

    def test_incomplete_model_data(self):
        params = {key: f"{value:0256b}" for key, value in audit.expected_init(False).items()}
        params.update(READ_MODE="00", WRITE_MODE="00")
        ram = dict(type="SB_RAM40_4K", parameters=params)
        self.assertIs(audit.memory({"a": ram}, ram["type"], False), ram)
        for cells in ({}, {"a": ram, "b": ram}, {"a": dict(ram, parameters={})},
                      {"a": dict(ram, parameters=dict(params, READ_MODE="10"))},
                      {"a": dict(ram, parameters=dict(params, INIT_1="x"*256))}):
            with self.assertRaises(ValueError):
                audit.memory(cells, ram["type"], False)
