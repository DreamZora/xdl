"""Pin identities, protocol remaps and source diagnostics at MCU scale."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..stage7a.runner import invoke, success
from . import generate, replay, wiring


COMPILER = Path("target/release/xumi").resolve()


class Contracts(unittest.TestCase):
    def test_unchanged_width_cannot_hide_direction_or_rtl_name_change(self):
        pin = dict(msb=31, lsb=0, role="input", sv=dict(name="awaddr"), v=dict(name="awaddr"))
        wiring._port(pin, "awaddr", "input", 32, "Mcu.bridge.awaddr")
        for role, width in (("output", 32), ("input", 31)):
            with self.assertRaisesRegex(ValueError, "Mcu.bridge.awaddr expected"):
                wiring._port(pin, "awaddr", role, width, "Mcu.bridge.awaddr")
        pin["v"]["name"] = "araddr"
        with self.assertRaisesRegex(ValueError, "unexpected v name araddr"):
            wiring._port(pin, "awaddr", "input", 32, "Mcu.bridge.awaddr")

    def test_exchanged_devices_keep_selects_in_scope_and_swap_all_replies(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            generate.materialize(work, "scale")
            source = (work / "Mcu.xdl").read_text()
            swapped = wiring._swap_select(source, "extra0", "extra1")
            swapped = wiring._swapped_returns(swapped, "extra0", "extra1", wiring.RESPONSE)
            for a, b in (("extra0", "extra1"), ("extra1", "extra0")):
                self.assertLess(swapped.index(f"let select_{b} ="), swapped.index(f"inst {a} ="))
                child = swapped.split(f"inst {a} =")[1].split(")")[0]
                self.assertIn(f"psel = select_{b},", child)
                for p in ("pready", "prdata", "pslverr"):
                    self.assertIn(f"select_{a} ? {b}.{p}", swapped)


@unittest.skipUnless(COMPILER.is_file(), "requires cargo build --release")
class Compiled(unittest.TestCase):
    def test_injected_faults_and_restoration(self):
        for name in ("full", "scale"):
            with self.subTest(name=name), TemporaryDirectory() as temp:
                work = Path(temp)
                generate.materialize(work, name)
                original = replay.files(work)
                cmd = [COMPILER, *replay.command(work, "Mcu")]
                result = wiring.faults(work, name, cmd)
                self.assertEqual(replay.files(work), original)
                self.assertTrue(result["restored"])
                self.assertEqual(result["stale_maps"], 6 if name == "scale" else 5)
                errors = result["diagnostics"]
                self.assertRegex(errors["address"], r"Mcu.bridge.awaddr .+AxiApb.xdl:.+"
                                 r"Mcu.soc.s2_awaddr .+CoreFabric.xdl:.+Mcu.soc.s2_araddr")
                self.assertRegex(errors["missing"], "Mcu.bridge.awprot.*Mcu.soc.s2_awprot")
                self.assertRegex(errors["direction"], "Mcu.bridge.awready.*Mcu.soc.s2_awvalid")
                self.assertRegex(errors["select"], "Mcu.uart.psel.*select_uart.*select_gpio")
                self.assertRegex(errors["return"], "Mcu.uart.prdata.*Mcu.gpio.prdata")
                if name == "scale":
                    self.assertRegex(errors["group"], "Mcu.extra0.psel.*select_extra0.*select_extra1")

    def test_moved_page_and_remap_semantics(self):
        with TemporaryDirectory() as temp:
            work = Path(temp)
            generate.materialize(work, "moved")
            cmd = [COMPILER, *replay.command(work, "Mcu")]

            def emit(fmt):
                return json.loads(success(invoke(work, cmd, "--emit", fmt)))

            mapping = emit("map")
            counts = wiring.check("moved", mapping)
            self.assertEqual((counts["axi_fields"], counts["apb_fields"]), (19, 70))
            self.assertEqual(wiring.decode("moved", emit("ir"))["base"], 8192)
            mapping["paths"]["Mcu.soc.core.bridge"] = "AxiBridge$CLEAR_WORD$1025"
            with self.assertRaisesRegex(ValueError, "Mcu.soc.core.bridge expected"):
                wiring.check("moved", mapping)
            # References alone cannot distinguish psel from !psel.
            path = work / "Mcu.xdl"
            path.write_text(path.read_text().replace("psel = select_uart,", "psel = !select_uart,"))
            wiring.check("moved", emit("map"))
            with self.assertRaisesRegex(ValueError, "Mcu.uart.psel expected direct"):
                wiring.decode("moved", emit("ir"))
