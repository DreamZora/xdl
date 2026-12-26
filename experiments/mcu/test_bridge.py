"""Independent APB trace checks and directed AXI translation examples."""
import unittest

from .bridge import Bridge, IDLE, INPUTS, OUTPUTS, audit, check_apb, suite


RESET = (dict(rst=1), {}, None)
SETUP = dict(psel=1, paddr=0x12345678, pwrite=1, pstrb=3, pwdata=0x80, pprot=6)
ACCESS = dict(SETUP, penable=1)
DONE = dict(ACCESS, pready=1)


def row(**pins):
    # Model internal MCU probes, with some unrelated pins and no AXI port.
    before = dict(psel=0, penable=0, pwrite=0, paddr=0, pstrb=0, pwdata=0,
                  pprot=0, pready=0, prdata=0, pslverr=0, retire=1)
    return dict(rst=0), {}, before | pins


class ApbTest(unittest.TestCase):
    def test_adjacent_transfers_ignore_nonterminal_error_and_ready(self):
        read = dict(psel=1, paddr=42)
        setup = dict(SETUP, pready=1, pslverr=1)
        rows = [RESET, row(**setup), row(**ACCESS, pslverr=1), row(**DONE),
                row(**read), row(**read, penable=1, pready=1, pslverr=1)]
        self.assertEqual(check_apb(rows), dict(setups=2, reads=1, writes=1, errors=1,
                                              stalls=1, longest_stall=1, cancelled=0))

    def test_no_orphan_repeated_or_interrupted_access(self):
        for trace, message in (([DONE], "without setup"),
                               ([SETUP, DONE, DONE], "without setup"),
                               ([SETUP, SETUP], "expected APB access"),
                               ([SETUP, ACCESS, {}], "expected APB access"),
                               ([SETUP, ACCESS], "unfinished"),
                               ([dict(psel=1, pstrb=1)], "read with nonzero"),
                               ([dict(paddr=4)], "while idle"),
                               ([SETUP, dict(DONE, pslverr=2)], "pslverr")):
            with self.subTest(trace=trace), self.assertRaisesRegex(ValueError, message):
                check_apb([RESET, *[row(**p) for p in trace]])
        rows = [RESET, row(**SETUP), row(**ACCESS), RESET, row()]
        self.assertEqual(check_apb(rows)["cancelled"], 1)

    def test_request_stays_stable_until_and_including_completion(self):
        for name in ("paddr", "pwrite", "pwdata", "pstrb", "pprot"):
            corrupted = row(**(DONE | {name: DONE[name] ^ 1}))
            with self.assertRaisesRegex(ValueError, "sample 4 " + name):
                check_apb([RESET, row(**SETUP), row(**ACCESS), corrupted])


class BridgeTest(unittest.TestCase):
    def test_raw_addr_and_fault_on_read_after_partial_write(self):
        b = Bridge()

        def edge(**pins):
            old = b.outputs()
            inputs, after, before = b.step(IDLE | pins)
            self.assertEqual(before, old)
            self.assertEqual(after, b.outputs())
            self.assertEqual(inputs.keys(), INPUTS.keys())
            self.assertEqual(after.keys(), OUTPUTS.keys())
            return after

        initial = edge(rst=1)
        edge(wvalid=1, wdata=0xDEAD, wstrb=3, arvalid=1, araddr=0xFFFFFFFD, arprot=7)
        setup = edge()
        self.assertEqual((setup["psel"], setup["penable"], setup["paddr"], setup["pprot"],
                          setup["pstrb"], setup["pwdata"]), (1, 0, 0xFFFFFFFD, 7, 0, 0))
        access = edge(pready=1, awvalid=1, awaddr=8)
        self.assertEqual(access, dict(setup, penable=1, awready=0))
        self.assertEqual(edge(), access)
        reply = edge(pready=1, pslverr=1, prdata=0xBAD)
        self.assertEqual((reply["rvalid"], reply["rresp"], reply["rdata"]), (1, 2, 0))
        self.assertEqual(edge(bready=1), reply)
        self.assertEqual(edge(rready=1)["psel"], 0)
        write = edge()
        self.assertEqual((write["pwrite"], write["paddr"], write["pwdata"]), (1, 8, 0xDEAD))
        self.assertEqual(edge(rst=1), initial)

    def test_masks_and_cancellations(self):
        _, report = suite()
        self.assertEqual(report["effects"], dict(clears=1, writes=21, masks=16))
        self.assertEqual(report["apb"], dict(setups=49, writes=23, reads=24, cancelled=2,
                                            errors=2, stalls=44, longest_stall=9))
        axi = report["axi"]
        self.assertEqual(axi["handshake_order"], dict(aw_first=6, w_first=5, together=16))
        self.assertTrue(all(v > 0 for v in axi["stalls"].values()))
        # Two writes completed downstream, then reset cancelled the reply.
        self.assertEqual(axi["handshakes"]["b"], report["apb"]["writes"] - 2)
        for ch in ("b", "r"):
            self.assertEqual(axi["responses"][ch]["10"], 1)

    def test_wrong_error_translation_and_corrupt_setup(self):
        rows, _ = suite()
        n = next(i for i, (_, out, _) in enumerate(rows) if out["rresp"] == 2)
        rows[n][1]["rdata"] = 1
        with self.assertRaisesRegex(ValueError, f"sample {n+1} rdata"):
            audit(rows)
        rows, _ = suite()
        for _, _, old in rows:
            if old["psel"] and old["pwrite"]:
                old["pprot"] ^= 1
                if old["penable"]:
                    break
        with self.assertRaisesRegex(ValueError, "APB expected"):
            audit(rows)
