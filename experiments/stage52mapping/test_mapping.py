"""Negative checks with no external tools or stored device outputs."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.mapping import choose, inspect, operations, profile
from xumi_tools.mapping.__main__ import compare


HERE = Path(__file__).resolve().parent


class MappingTests(unittest.TestCase):
    def setUp(self):
        self.text = (HERE/"up5k.toml").read_text()
        self.target = profile(self.text.encode())
        self.cap = self.target["capabilities"]
        self.unit = dict(format="xumi-ir-v1", module="Child", source="Child.xum", nodes=[
            dict(op="ref", width=8), dict(op="ref", width=8),
            dict(op="umul", args=[0, 1], at={}, width=16)])
        self.rows = operations(self.unit, self.cap)[1]
        ports = dict(out=dict(direction="output", bits=[4]))
        self.raw = dict(ports=ports, cells={"m": dict(type="$mul", attributes=dict(src="site"),
            parameters=dict(A_WIDTH="1000", B_WIDTH="1000", Y_WIDTH="10000",
                            A_SIGNED="0", B_SIGNED="0"))})
        self.net = dict(ports=ports, cells={
            "block": dict(type="SB_MAC16", connections=dict(O=[2]), port_directions=dict(O="output"),
                          attributes=dict(src="site|tech.v"), parameters=dict(A_SIGNED="0", B_SIGNED="0")),
            "reg": dict(type="ff", connections=dict(D=[2], Q=[4]),
                        port_directions=dict(D="input", Q="output"))})

    def audit(self):
        return inspect(self.raw, self.net, self.rows, self.cap)

    def test_unsupported_is_never_downgraded(self):
        self.assertEqual(choose(self.target, []), "gates")
        self.assertEqual(choose(self.target, ["product"]), "rtlil")
        for kinds in (["ram"], ["ram", "product"], ["product", "product"]):
            with self.assertRaises(ValueError):
                choose(self.target, kinds)
        self.unit["nodes"][0]["width"] = 7
        self.unit["nodes"][2]["width"] = 15
        with self.assertRaisesRegex(ValueError, "unsupported product"):
            operations(self.unit, self.cap)

    def test_no_script_in_target(self):
        for a, b in (("synth_ice40", "synth_ice40; clean"), ("-dsp", "-dsp; clean"),
                     ("-dsp", "-top"), ("8, 8", "true, 8"), ("version = 1", "version = true"),
                     ("B_SIGNED", "A_SIGNED"), ("modes", "unexpected")):
            with self.subTest(b=b), self.assertRaises(ValueError):
                profile(self.text.replace(a, b).encode())

    def test_shared_definition_has_separate_instances(self):
        project = dict(format="xumi-project-v1", top="Root", definitions=dict(
            Root=dict(format="xumi-ir-v1", nodes=[], instances=dict(
                a=dict(definition="Child"), b=dict(definition="Child"))), Child=self.unit))
        top, rows = operations(project, self.cap)
        self.assertEqual(top, "Root")
        self.assertEqual(sorted(r["instance"] for r in rows["product"]), ["Root.a", "Root.b"])

    def test_same_cell_count_disconnected_from_top(self):
        self.assertEqual(self.audit()["product"]["block"], dict(pin="O", live_bits=1))
        self.net["cells"]["reg"]["connections"]["D"] = [3]
        with self.assertRaisesRegex(ValueError, "disconnected"):
            self.audit()

    def test_wrong_sign_and_unrelated_site(self):
        cell = self.net["cells"]["block"]
        cell["parameters"]["B_SIGNED"] = "1"
        with self.assertRaisesRegex(ValueError, "origin or sign"):
            self.audit()
        cell["parameters"]["B_SIGNED"] = "0"
        cell["attributes"]["src"] = "other_site|tech.v"
        with self.assertRaisesRegex(ValueError, "origin or sign"):
            self.audit()

    def test_lost_before_or_after_mapping(self):
        self.net["cells"].pop("block")
        with self.assertRaisesRegex(ValueError, "found 0"):
            self.audit()
        self.raw["cells"].clear()
        with self.assertRaisesRegex(ValueError, "changed product in RTLIL"):
            self.audit()

    def test_no_file_substitution(self):
        with TemporaryDirectory() as temp:
            saved, generated = Path(temp)/"saved", Path(temp)/"new"
            saved.mkdir()
            generated.mkdir()
            (generated/"net").write_bytes(b"net")
            with self.assertRaisesRegex(ValueError, "file set"):
                compare(saved, generated)
            (saved/"net").symlink_to(generated/"net")
            with self.assertRaisesRegex(ValueError, "different file: net"):
                compare(saved, generated)

    def test_materials_and_paired_observations(self):
        import json
        from xumi_tools.project.manifest import digest
        from .__main__ import MULT
        archive = json.loads((HERE/"results.json").read_bytes())
        self.assertEqual(len(archive["cases"]), 6)
        self.assertEqual(len(archive["rejections"]), 14)
        for op in ("umul", "smul", "ram"):
            hard = archive["cases"][op+"-hard"]
            logic = archive["cases"][op+"-logic"]
            self.assertEqual((hard["backend"], logic["backend"]), ("rtlil", "gates"))
            for key in ("profile", "inputs", "stimulus", "bench", "replay"):
                self.assertEqual(hard[key], logic[key])
            for key in ("ir.json", "sources.json"):
                self.assertEqual(hard["artifacts"][key], logic["artifacts"][key])
            self.assertNotEqual(hard["artifacts"]["design.il"], logic["artifacts"]["design.il"])
            ram = op == "ram"
            target = HERE/("hx1k.toml" if ram else "up5k.toml")
            self.assertEqual(hard["profile"], digest(target))
            key = "ram" if ram else "product"
            primitive = profile(target.read_bytes())["capabilities"][key]["cell"]
            self.assertEqual(hard["cells"][primitive], 1)
            self.assertNotIn(primitive, logic["cells"])
            block, = hard["matches"][key].values()
            self.assertEqual(block["live_bits"], 16)
            if ram:
                self.assertEqual(hard["replay"]["observations"], 3079)
            else:
                self.assertEqual(hard["replay"], dict(pairs=65536))
                self.assertEqual(hard["bench"], digest(MULT/"bench.sv"))
