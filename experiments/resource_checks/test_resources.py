"""Exercise the public CLI with actual Xumi inputs and fresh temporary outputs."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from xumi_tools.resources.inventory import inventory
from xumi_tools.resources.synthesis import combinational_depth, raw_counts

from . import ALL, COMPILER, MAC, RAM, RELAY, ROM


class ResourceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)

    def save(self, obj, name="before.json"):
        path = self.work / name
        path.write_text(json.dumps(obj))
        return path

    def cli(self, *args, error=None):
        result = subprocess.run([sys.executable, "-m", "xumi_tools.resources",
                                 "--compiler", COMPILER, *args], capture_output=True, timeout=90)
        if error is not None:
            self.assertEqual(result.returncode, 1, result)
            self.assertFalse(result.stdout)
            failure = json.loads(result.stderr)
            self.assertEqual(failure["code"], error, failure)
            return failure
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def test_depth_edit_and_undo(self):
        args = [RAM, *ALL, "-P", "D=3"]
        start = self.cli(*args)
        prior = self.save(start)
        self.assertEqual(start["estimate"]["read_register_bits"], 8)
        bank = start["definitions"]["Ram"]["items"]["cells"]
        self.assertEqual((bank["mode"], bank["masked"], bank["at"]["line"]), ("read_old", True, 9))
        now = self.cli(RAM, *ALL, "-P", "D=5", "--compare", prior)
        diff = now["comparison"]
        self.assertEqual(diff["inputs"]["effective_params"], ["D"])
        self.assertEqual(list(diff["edits"]), ["Ram.cells"])
        self.assertEqual(diff["estimate"]["storage_bits"], 16)
        self.assertEqual(set(diff["generic"]), {"sv", "v", "rtlil", "gates"})
        for target, delta in diff["generic"].items():
            raw = now["generic"][target]["raw"]
            self.assertFalse(raw["bank_mismatches"])
            self.assertEqual([raw["read_ports"], raw["write_ports"]],
                             [0, 0] if target == "gates" else [1, 1])
            self.assertEqual(delta["mapped"]["flops"], 16)
            self.assertEqual(delta["mapped"]["comb_cells"], 48 if target == "gates" else 43)
        self.assertEqual(self.cli(*args, "--verify-report", prior), start)

    def test_image_change_with_same_counts(self):
        image = self.work / "code.hex"
        image.write_bytes(Path("examples/storage/rom.hex").read_bytes())
        args = [ROM, "--image", f"CODE={image}"]
        start = self.cli(*args)
        self.assertEqual(start["estimate"]["write_ports"], 0)
        self.assertEqual(start["estimate"]["storage_bits"], 24)
        prior = self.save(start)
        image.write_text("0a\n00\nff\n")
        diff = self.cli(*args, "--compare", prior)["comparison"]
        self.assertEqual(diff["inputs"]["images"], ["CODE"])
        self.assertEqual(diff["direct_paths"], ["Rom"])
        self.assertEqual(list(diff["edits"]), ["Rom.table"])
        self.assertEqual(len(diff["outputs"]), 4)
        self.assertFalse(any(diff["estimate"].values()))
        self.cli(*args, "--verify-report", prior, error="E_STALE_REPORT")
        image.write_text("gg\n")
        self.cli(*args, error="E_IMAGE")
        image.write_bytes(Path("examples/storage/rom.hex").read_bytes())
        self.assertEqual(self.cli(*args), start)

    def test_shared_leaf_movement_and_affected_paths(self):
        path = self.work / "Mac1.xum"
        source = Path(MAC[2]).read_bytes()
        path.write_bytes(source)
        args = [*MAC[:2], path, *MAC[3:]]
        before = self.cli(*args)
        self.assertEqual(len(before["paths"]), 5)
        self.assertEqual(len(before["definitions"]), 3)
        self.assertEqual(before["estimate"]["register_bits"], 96)
        path.write_bytes(b"// shifted\n" + source)
        diff = self.cli(*args, "--compare", self.save(before))["comparison"]
        self.assertEqual(diff["direct_paths"], ["Mac2.first", "Mac2.second"])
        self.assertEqual(diff["affected_paths"], ["Mac2", "Mac2.first", "Mac2.second"])
        self.assertEqual(len(diff["moved"]), 6)
        self.assertFalse(diff["edits"])

    def test_manifest(self):
        rig = self.cli("experiments/hierarchy_probe/rig/xumi.toml")
        self.assertEqual(len(rig["paths"]), 25)
        self.assertEqual(len(rig["inputs"]["timing"]), 2)
        self.assertEqual(rig["estimate"]["register_bits"], 190)
        self.assertEqual(rig["paths"]["Rig.p.fast.count"], "Counter$W$8")
        self.assertEqual(rig["paths"]["Rig.stats.count"], "Counter$W$16")
        self.assertFalse(rig["generic"])
        self.assertEqual(len(rig["generic_not_run"]), 4)
        self.assertEqual(rig["device"], "not_run")

    def test_timing_change_and_specialization(self):
        timing = self.work / "board.xumt"
        text = Path("examples/mapping/board.xumt").read_text()
        timing.write_text(text)
        args = ["examples/mapping/TraceTop.xum", "--lib", "examples/mapping/TraceLane.xum",
                "--timing", timing]
        prior = self.save(self.cli(*args))
        timing.write_text(text.replace("10ns", "9ns"))
        diff = self.cli(*args, "--compare", prior)["comparison"]
        self.assertEqual(diff["inputs"]["timing"], [str(timing)])
        self.assertFalse(diff["affected_paths"])
        self.assertFalse(diff["outputs"])
        self.cli(*args, "--verify-report", prior, error="E_STALE_REPORT")
        changed = self.cli(*args, "-P", "RIGHT_STEP=2", "--compare", prior)["comparison"]
        self.assertEqual(changed["paths"], ["TraceTop.right"])

    def test_cross_domain_reset_release_and_latch(self):
        r = self.cli(*RELAY, *ALL)
        self.assertEqual(r["estimate"]["synchronizer_bits"], 16)
        self.assertEqual(r["estimate"]["reset_release_bits"], 4)
        self.assertEqual(r["estimate"]["state_bits"], 104)
        for t, s in r["generic"].items():
            self.assertFalse(s["raw"]["bank_mismatches"])
            self.assertEqual(list(s["raw"]["banks"]), [] if t == "gates" else ["queue.link$slots"])
            self.assertEqual(s["mapped"]["flops"], 102)
        latch = self.cli("examples/clocks/high.xum", "--synth", "sv")
        self.assertEqual(latch["estimate"]["latch_bits"], 1)
        self.assertEqual(latch["generic"]["sv"]["mapped"]["latches"], 1)

    def test_bank_array(self):
        report = self.cli("examples/conv/TileQueue.xum", "--lib", "examples/conv/tile_bank.xum", *ALL)
        self.assertEqual(report["estimate"]["state_bits"], 526)
        for t, s in report["generic"].items():
            self.assertFalse(s["raw"]["bank_mismatches"])
            self.assertEqual(len(s["raw"]["banks"]), 0 if t == "gates" else 8)
            self.assertEqual(s["mapped"]["flops"], 526 if t == "gates" else 527)

    def test_duplicate_bank_and_compile_failure(self):
        from experiments.conv.edits import duplicate
        from experiments.example_history import ROOT as HISTORY

        path = self.work / "TileQueue.xum"
        path.write_bytes((HISTORY / "examples/conv/TileQueue.xdl").read_bytes())
        before = self.cli(path, *ALL)
        edit = duplicate(path.read_text())
        path.write_text(edit)
        now = self.cli(path, *ALL, "--compare", self.save(before))
        diff = now["comparison"]
        self.assertEqual(diff["estimate"]["storage_bits"], 64)
        self.assertEqual(list(diff["edits"]), ["TileQueue.mirror"])
        for t, costs in diff["generic"].items():
            self.assertEqual(costs["mapped"]["flops"], 0)
            self.assertEqual(costs["raw"]["read_ports"], int(t != "gates"))
        path.write_text(edit.replace("read_now(mirror,", "read_now(absent,"))
        error = self.cli(path, *ALL, error="E_RAM")
        self.assertEqual(error["diagnostic"]["primary"]["line"], 43)
        path.write_text(edit)
        self.assertEqual(self.cli(path, *ALL, "--compare", self.save(before)), now)

    def test_invalid_source_and_missing_tool(self):
        failure = self.cli(RAM, "-P", "D=0", error="E_PARAM")
        self.assertEqual(failure["diagnostic"]["primary"]["file"], RAM)
        self.cli("examples/clocks/both.xum", error="E_TARGET")
        self.cli(RAM, "--synth", "sv", "--yosys", self.work / "none", error="E_TOOL")
        self.cli(RAM, "-P", "D=2", "-P", "D=3", error="E_INPUT")

    def test_stale_evidence(self):
        saved = json.loads(subprocess.check_output([COMPILER, RAM, "--emit", "netmap"]))
        self.cli(RAM, "--verify-map", self.save(saved))
        self.cli(RAM, "-P", "D=3", "--verify-map", self.save(saved), error="E_STALE_MAP")
        saved["paths"]["Ram"] = "WrongRoot"
        self.cli(RAM, "--verify-map", self.save(saved), error="E_STALE_MAP")
        result = self.cli(RAM)
        self.cli("examples/storage/fifo.xum", "--compare", self.save(result), error="E_RESOURCES")
        self.cli(RAM, "--synth", "gates", "--compare", self.save(result), error="E_RESOURCES")
        result["estimate"]["storage_bits"] = 0
        failure = self.cli(RAM, "--compare", self.save(result), error="E_RESOURCES")
        self.assertIn("digest mismatch", failure["message"])

    def test_mismatched_artifacts(self):
        request = dict(version=1, top=RAM, emit=["ir", "netmap", "sv", "v", "rtlil", "gates"])
        reply = subprocess.check_output([COMPILER, "--session-v1"], input=json.dumps(request).encode())
        art = json.loads(reply)["artifacts"]
        lines = {RAM: Path(RAM).read_text().splitlines()}
        inputs = self.cli(RAM)["inputs"]
        for corruption in ("write", "path", "output", "location"):
            wrong = deepcopy(art)
            bank = wrong["netmap"]["definitions"]["Ram"]["memories"]["cells"]
            if corruption == "write":
                bank["write"]["mask"] = None
            elif corruption == "path":
                wrong["netmap"]["paths"]["Ram"] = "Another"
            elif corruption == "output":
                wrong["gates"] += "\n"
            else:
                bank["source"]["line"] += 1
            with self.subTest(corruption=corruption), self.assertRaises(ValueError):
                inventory(wrong, lines, inputs)

    def test_actual_ports_and_levels(self):
        report = self.cli(RAM)
        memory = dict(type="$mem_v2", parameters=dict(MEMID="cells", WIDTH="1000",
                                                       SIZE="101", RD_PORTS="1", WR_PORTS="10"))
        raw = raw_counts({"mem": memory}, report, "sv")
        self.assertEqual(raw["bank_mismatches"]["cells"]["observed"]["write_ports"], 2)

        def gate(inputs, output):
            return dict(connections={"A": inputs, "Y": [output]},
                        port_directions={"A": "input", "Y": "output"})

        logic = {"a": gate([7], 8), "b": gate([8, 9], 10), "c": gate([10, 8], 11)}
        self.assertEqual(combinational_depth(logic), 3)
        with self.assertRaises(ValueError):
            combinational_depth({"loop": gate([8], 8)})
