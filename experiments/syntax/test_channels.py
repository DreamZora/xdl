from dataclasses import replace
import unittest

from .dump_ir import module_ir
from .frontend import compile_source
from .project import Project
from .verify_ir import verify
from .verify_rtl import ROOT


EVENT = (ROOT / "examples/storage/event.xum").read_text()
FIFO = (ROOT / "examples/storage/async_fifo.xum").read_text()


class ChannelTests(unittest.TestCase):
    def test_event_ir(self):
        d = compile_source(EVENT)
        ir = module_ir(d, "event.xum")
        ch = ir["channels"]["link"]
        self.assertEqual((ch["source"], ch["destination"]), ("src", "dst"))
        self.assertEqual((ch["stages"], ch["reset"], ch["depth"]), (2, "flush_both", 1))
        self.assertEqual(ir["nodes"][ch["offer"]]["signal"], "valid_in")
        self.assertEqual(ir["nodes"][ch["accept"]]["signal"], "ready_out")
        self.assertEqual(ir["signals"]["link.ready"]["domain"], "src")
        self.assertEqual(ir["signals"]["link.valid"]["domain"], "dst")

    def test_endpoint_errors(self):
        send = "send link(valid_in)"
        accept = "accept link(ready_out)"
        for before, after, code in (
            ("to dst", "to src", "E_CHANNEL"),
            ("to dst", "to missing", "E_CHANNEL"),
            ("falling(clk_dst)", "falling(clk_src)", "E_CHANNEL"),
            ("falling(clk_dst) reset async_sync low(rst_n)", "falling(clk_dst) reset none", "E_CHANNEL"),
            (send, "", "E_CHANNEL"), (accept, "", "E_CHANNEL"),
            (send, send + " " + send, "E_DUP"),
            (accept, accept + " " + accept, "E_DUP"),
            (send, "send missing(valid_in)", "E_CHANNEL"),
            (send, accept, "E_CDC"),
            (accept, "accept link(valid_in)", "E_CDC"),
            ("link.ready", "link.valid", "E_CDC"),
            ("link.valid", "link.data", "E_NAME"),
        ):
            with self.subTest(before=before, after=after), self.assertRaisesRegex(ValueError, code):
                compile_source(EVENT.replace(before, after))
        partial = EVENT.replace("in rst_n: reset", "in rst_n: reset, in other: reset")
        with self.assertRaisesRegex(ValueError, "E_CHANNEL"):
            compile_source(partial.replace("low(rst_n)", "low(other)", 1))

    def test_ir_rechecks_direction_and_endpoint_presence(self):
        d = compile_source(EVENT)
        link = d.channels["link"]
        for ch in (replace(link, offer=link.accept), replace(link, accept=None),
                   replace(link, mode="unknown"), replace(link, destination=link.source)):
            d.channels["link"] = ch
            with self.assertRaisesRegex(ValueError, "E_IR"):
                verify(d)

    def test_two_bridges_share_one_release_per_domain(self):
        text = EVENT.replace("sync src {", """channel echo: event_bridge from dst to src
            sync src {
                accept echo(link.ready)""").replace("sync dst {", """sync dst {
                send echo(link.valid)""")
        rtl = compile_source(text.replace("low(rst_n)", "high(rst_n)")).rtl()
        self.assertEqual(rtl.count("or posedge rst_n)"), 2)
        self.assertIn("posedge clk_src or posedge xumi$src$reset", rtl)
        self.assertIn("negedge clk_dst or posedge xumi$dst$reset", rtl)

    def test_pointer_width_and_payload(self):
        for depth in (2, 4, 8, 512):
            d = compile_source(FIFO, {"D": depth, "W": 17})
            ir = module_ir(d, "async_fifo.xum")
            link = ir["channels"]["link"]
            self.assertEqual(link["mode"], "async_fifo")
            self.assertEqual((link["depth"], link["width"]), (depth, 17))
            self.assertEqual(link["gray_pointer_width"], depth.bit_length())
            self.assertEqual(ir["nodes"][link["payload"]]["signal"], "data_in")
            self.assertEqual(ir["signals"]["link.data"]["domain"], "dst")
            self.assertEqual(ir["signals"]["link.data"]["type"], "uint[17]")

    def test_illegal_queue_parameters_and_operands(self):
        for depth in (1, 3, 5, 9):
            with self.subTest(depth=depth), self.assertRaisesRegex(ValueError, "E_CHANNEL.*depth"):
                compile_source(FIFO, {"D": depth})
        for before, after, code in (
            ("async_fifo[W, D]", "async_fifo[0, D]", "E_CHANNEL"),
            ("valid_in, data_in)", "valid_in, valid_in)", "E_TYPE"),
            ("valid_in, data_in)", "valid_in, link.data)", "E_CDC"),
            ("valid_in, data_in)", "valid_in)", "E_SYNTAX"),
            ("link.data", "data_in", "E_CDC"),
            ("link.data", "link.valid", "E_TYPE"),
        ):
            with self.subTest(after=after), self.assertRaisesRegex(ValueError, code):
                compile_source(FIFO.replace(before, after))

    def test_invalid_payload_in_ir(self):
        d = compile_source(FIFO)
        link = d.channels["link"]
        for bad in (replace(link, depth=3), replace(link, payload=None),
                    replace(link, payload=link.offer), replace(link, payload=d.drives["data_out"])):
            d.channels["link"] = bad
            with self.assertRaisesRegex(ValueError, "E_IR"):
                verify(d)

    def test_queue_resize_recovery_with_destination_declared_first(self):
        header, blocks = FIFO.split("    sync src {")
        sender, receiver = blocks.split("    sync dst {")
        source = header + "    sync dst {" + receiver.rstrip()[:-1] + "    sync src {" + sender + "}"
        files = {"queue": source}
        project = Project()
        for depth in (4, 3, 8, 4):
            if depth == 3:
                errors = []
                for compiler in (project, Project()):
                    with self.assertRaisesRegex(ValueError, "E_CHANNEL") as error:
                        compiler.build(files, "AsyncFifo", {"D": depth})
                    errors.append(str(error.exception))
                self.assertEqual(*errors)
                continue
            hot = project.build(files, "AsyncFifo", {"D": depth})
            cold = Project().build(files, "AsyncFifo", {"D": depth})
            self.assertEqual((hot.rtl(), hot.ir()), (cold.rtl(), cold.ir()))
            self.assertEqual(hot.rtl(), compile_source(source, {"D": depth}).rtl(source="queue"))
