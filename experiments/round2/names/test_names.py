import unittest

from . import explain, parse, propose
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

    def test_global_loosening_admits_channel_named_send(self):
        text = EVENT.replace("link", "send")
        with self.assertRaisesRegex(ValueError, "8:13: E_NAME"):
            parse(text, "context")
        ch = parse(text, "reduced").design.channels["send"]
        self.assertEqual((ch.offer.value, ch.accept.value), ("valid_in", "ready_out"))
        with self.assertRaisesRegex(ValueError, "local binding"):
            propose(text, "send")

    def test_refuse_unrelated_or_stale_diagnostic(self):
        msg = "M.xdl:1:37: E_NAME: expected an identifier, got send (end column 41)"
        self.assertEqual(explain(LOCAL, msg).suggested, "send_data")
        with self.assertRaisesRegex(ValueError, "declaration"):
            explain("\n" + LOCAL, msg)
        with self.assertRaisesRegex(ValueError, "identifier diagnostic"):
            explain(LOCAL, msg.replace("E_NAME", "E_SYNTAX"))

    def test_frozen_inputs_and_archived_proposals(self):
        import json
        from pathlib import Path
        from .runner import CASES, INPUTS, TARGETS, conflict, load
        report = json.loads(Path(__file__).with_name("results.json").read_text())
        self.assertFalse(report["quick"])
        self.assertEqual(report["inputs"], INPUTS)
        self.assertEqual(set(report["cases"]), set(CASES))
        for key, (name, word, line, col, count) in CASES.items():
            text = load(key)
            bad = conflict(text, name, word)
            record = report["cases"][key]
            libs = (load("dsp/CordicShift"),) if key == "dsp/Cordic" else ()
            opts = dict(libs=libs, isolated=key == "conv/Quant")
            proposal = explain(bad, record["diagnostic"], **opts)
            self.assertEqual(record["spans"], [list(x) for x in proposal.spans])
            self.assertEqual(record["spans"][0], [line, col, col + len(word)])
            self.assertEqual(record["edits"], count)
            self.assertEqual(record["changed_lines"], len({x[0] for x in proposal.spans}))
            self.assertEqual(record["suggestion"], proposal.suggested)
            self.assertEqual(propose(bad, word, preferred=name, **opts).repaired, text)
            expected = {name, proposal.suggested}
            if key == "rle/Rle":
                expected.add("alias")
            self.assertEqual(set(record["outputs"]), expected)
            for output in record["outputs"].values():
                self.assertEqual(set(output), set(TARGETS))
                for fingerprint in output.values():
                    self.assertEqual(len(bytes.fromhex(fingerprint)), 32)
        self.assertEqual(set(report["channels"]), {"storage/event", "storage/async_fifo"})
        for key, record in report["channels"].items():
            sites = sorted([list(t) for t in parse(load(key)).syntax], key=lambda t: t[1:])
            self.assertEqual(record["statements"], sites)
            self.assertIn("8:5: E_SYNTAX:", record["diagnostic"])

    def test_channel_compatibility_archive(self):
        import json
        from pathlib import Path
        from .runner import load
        path = Path(__file__).with_name("channels-8c.json")
        report = json.loads(path.read_text())
        old = json.loads(path.with_name("results.json").read_text())
        self.assertEqual(set(report["channels"]), set(old["channels"]))
        for key, record in report["channels"].items():
            text = load(key)
            self.assertEqual(record["statements"], old["channels"][key]["statements"])
            self.assertEqual(len(bytes.fromhex(record["ir_sha256"])), 32)
            spec = parse(text).design.channels["link"]
            fields = {
                f"link.{name}": dict(domain=owner, type="bit" if ty == "bit" else f"uint[{ty}]",
                                    at=dict(line=8, column=13, end_column=17))
                for name, ty, owner in spec.outputs()
            }
            self.assertEqual(record["fields"], fields)
            mixed = record["mixed"]
            self.assertIn("8:13: E_NAME:", mixed["ambiguous"])
            source = text.replace("send link(valid_in", "let send = valid_in\n        send link(send")
            proposal = explain(source, mixed["diagnostic"])
            self.assertEqual([list(x) for x in proposal.spans], mixed["spans"])
            ref = mixed["references"][0]
            line = proposal.repaired.splitlines()[ref["line"]-1]
            self.assertEqual(line[ref["column"]-1:ref["end_column"]-1], "send_data")
