import unittest

from . import parse, propose
from ...syntax.parser import KEYWORDS
from ...syntax.verify_rtl import ROOT


LOCAL = "module M(in x:bit, out q:bit) { let send = x drive q = send }"
EVENT = (ROOT / "examples/storage/event.xdl").read_text()


class Names(unittest.TestCase):
    def test_fresh_suggestion_preserves_comments_crlf_and_longer_names(self):
        text = ("// send\r\n" + LOCAL.replace("in x", "in send_data")
                .replace("= x", "= send_data").replace("drive", "// send\r\n\tdrive"))
        result = propose(text, "send")
        self.assertEqual(result.suggested, "send_data_1")
        self.assertEqual(result.repaired.count("send_data_1"), 2)
        self.assertEqual(result.repaired.count("// send\r\n"), 2)
        self.assertIn("= send_data //", result.repaired)
        for row, start, end in result.spans:
            self.assertEqual(text.split("\n")[row-1][start-1:end-1], "send")

    def test_policy_is_local(self):
        before = set(KEYWORDS)
        for key in ("send", "accept", "channel", "from", "to", "async_fifo", "event_bridge"):
            text = LOCAL.replace("send", key)
            parse(text, "reduced")
            if key in ("send", "accept", "channel"):
                parse(text, "context")
            else:
                with self.assertRaisesRegex(ValueError, "E_NAME"):
                    parse(text, "context")
            with self.assertRaisesRegex(ValueError, "E_NAME"):
                parse(text)
        self.assertEqual(KEYWORDS, before)

    def test_do_not_rewrite_a_channel_statement(self):
        mixed = EVENT.replace("send link(valid_in)", "let send = valid_in\n        send link(send)")
        for policy in ("context", "reduced"):
            ch = parse(mixed, policy).design.channels["link"]
            self.assertEqual((ch.offer.value, ch.accept.value), ("send", "ready_out"))
        repair = propose(mixed, "send")
        self.assertEqual(len(repair.spans), 2)
        self.assertIn("send link(send_data)", repair.repaired)
        self.assertNotIn("send_data link", repair.repaired)
        with self.assertRaisesRegex(ValueError, "local binding"):
            propose(EVENT, "send")

    def test_reject_public_ambiguous_and_reserved(self):
        for new in ("x", "if", "send", "M", "not an identifier", ""):
            with self.assertRaisesRegex(ValueError, "replacement"):
                propose(LOCAL, "send", preferred=new)
        public = "module M(in send:bit, out q:bit) { drive q=send }"
        with self.assertRaisesRegex(ValueError, "public input"):
            propose(public, "send")
        self.assertEqual(propose(public, "send", isolated=True).kind, "isolated_input")
        duplicate = LOCAL.replace("let send", "let send = x let send")
        with self.assertRaisesRegex(ValueError, "E_DUP"):
            propose(duplicate, "send")
        with self.assertRaisesRegex(ValueError, "another scope"):
            propose(LOCAL.replace("module M", "module send"), "send")

    def test_reject_clock_wrong_owner_and_dangling_tokens(self):
        for policy in ("context", "reduced"):
            with self.assertRaisesRegex(ValueError, "E_CDC"):
                parse(EVENT.replace("send link", "accept link"), policy)
            with self.assertRaisesRegex(ValueError, "E_"):
                parse("module M(in send", policy)
        source = EVENT.replace("clk_src", "channel")
        with self.assertRaisesRegex(ValueError, "local binding"):
            propose(source, "channel", isolated=True)
