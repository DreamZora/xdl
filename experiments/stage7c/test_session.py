"""A correct fresh build alone must not mask a stale UART edit."""

from types import SimpleNamespace
import unittest

from .session import FIFO, REBUILT, TOP, check_cache, check_sources


class SessionTests(unittest.TestCase):
    def test_uart_edits_only_rebuild_the_sender(self):
        self.assertEqual(list(map(len, REBUILT.values())), [2, 0, 1, 1, 1, 1])
        row = dict(ok=True, top=TOP, rebuilt=[TOP], reused=[FIFO], timing_rebound=True)
        check_cache(row, REBUILT["divider"])
        for invalid in [dict(rebuilt=[FIFO], reused=[TOP]), dict(reused=[FIFO, FIFO]),
                        dict(reused=[]), dict(timing_rebound=False)]:
            with self.assertRaises(ValueError):
                check_cache(row | invalid, REBUILT["comment"])

    def test_stale_source_span_module_header_or_instance_call(self):
        snapshot = SimpleNamespace(name="comment", div=8,
                                   source="// moved\nmodule UartTx(\n    inst queue = Fifo2")
        signature = {"parameters": {"DIV": 8}}
        instance = dict(definition=FIFO, at=dict(line=3, column=10, end_column=15))
        top = dict(source="UartTx.xum", at=dict(line=2, column=8, end_column=14),
                   signature=signature, parameters={"DIV": 8}, instances={"queue": instance})
        rtl = "module UartTx(  // xumi:UartTx.xum:2:8\n    Fifo2$W$8 queue();  // xumi:3:10\n"
        outputs = dict(ir={"definitions": {TOP: top, FIFO: {}}}, signature=signature,
                       sv=rtl, v=rtl)
        check_sources(snapshot, outputs)
        for mode, old in (("sv", "2:8"), ("v", "3:10")):
            with self.assertRaisesRegex(ValueError, "stale.*source"):
                check_sources(snapshot, outputs | {mode: rtl.replace(old, "1:1")})
        with self.assertRaisesRegex(ValueError, "divider"):
            check_sources(snapshot, outputs | {"signature": {"parameters": {"DIV": 3}}})
        instance["at"]["line"] = 2
        with self.assertRaisesRegex(ValueError, "queue IR span"):
            check_sources(snapshot, outputs)


if __name__ == "__main__":
    unittest.main()
