"""Negative traces exercise protocol failures even when no transfer completes."""
import unittest

from .protocol import check, structural


# Handwritten pins keep these checks independent of DUT port/field tables.
MASTER = dict(awvalid=1, awaddr=32, awprot=3, wvalid=1, wdata=32, wstrb=4,
              bready=1, arvalid=1, araddr=32, arprot=3, rready=1)
DEVICE = dict(awready=1, wready=1, bvalid=1, bresp=2, arready=1,
              rvalid=1, rdata=32, rresp=2)
IDLE = dict.fromkeys(MASTER | DEVICE, 0)
RESET = ({"rst": 1}, IDLE, None)
WRITE = dict(awvalid=1, awready=1, wvalid=1, wready=1)
READ = dict(arvalid=1, arready=1)
B = dict(bvalid=1, bready=1)
R = dict(rvalid=1, rready=1)


def row(**pins):
    all_pins = IDLE | pins
    return (dict(rst=0, **{p: all_pins[p] for p in MASTER}), {},
            {p: all_pins[p] for p in DEVICE})


class Protocol(unittest.TestCase):
    def test_offers_and_handshakes_differ(self):
        data = check([RESET, row(awvalid=1), row(**WRITE), row(**B),
                      row(awvalid=1, wvalid=1, wready=1), row(awvalid=1, awready=1),
                      row(bvalid=1, bresp=2), row(**B, bresp=2)])
        self.assertEqual(data["first_valid_order"], dict(aw_first=1, w_first=0, together=1))
        self.assertEqual(data["handshake_order"], dict(aw_first=0, w_first=1, together=1))
        self.assertEqual(data["stalls"]["aw"], 2)
        self.assertEqual(data["longest_stall"]["aw"], 1)
        self.assertEqual(data["responses"]["b"], {"00": 1, "01": 0, "10": 1, "11": 0})

    def test_source_holds_valid_and_all_payload_fields_until_transfer(self):
        for ch, prefix, fields in (
            ("aw", [], ("awaddr", "awprot")), ("w", [], ("wdata", "wstrb")),
            ("ar", [], ("araddr", "arprot")), ("b", [WRITE], ("bresp",)),
            ("r", [READ], ("rdata", "rresp")),
        ):
            valid, ready = ch + "valid", ch + "ready"
            rows = [RESET, *(row(**p) for p in prefix), row(**{valid: 1})]
            for pin in (valid, *fields):
                with self.subTest(signal=pin), self.assertRaisesRegex(
                        ValueError, f"sample {len(rows)+1} {pin}:"):
                    check([*rows, row(**{valid: 1, ready: 1, pin: 0 if pin == valid else 2})])

    def test_neither_ready_nor_same_edge_request_licenses_early_valid(self):
        for ch, request in (("b", WRITE), ("r", READ)):
            for ready in (0, 1):
                with self.assertRaisesRegex(ValueError, f"sample 2 {ch}valid: no prior"):
                    check([RESET, row(**request, **{ch + "valid": 1, ch + "ready": ready})])
        for beat, missing in (("aw", "w"), ("w", "aw")):
            with self.assertRaisesRegex(ValueError, f"sample 3 bvalid: no prior {missing}"):
                check([RESET, row(**{beat + "valid": 1, beat + "ready": 1}), row(bvalid=1)])

    def test_one_slot_with_no_same_edge_replacement(self):
        for ch, previous, reply in (("aw", WRITE, B), ("w", WRITE, B), ("ar", READ, R)):
            replacement = {ch + "valid": 1, ch + "ready": 1}
            for other in (reply, {}):
                with self.assertRaisesRegex(ValueError, f"sample 3 {ch}valid: repeated"):
                    check([RESET, row(**previous), row(**replacement, **other)])
            with self.assertRaisesRegex(ValueError, "sample 4 .*valid: no prior"):
                check([RESET, row(**previous), row(**reply), row(**reply)])
        overlap = [RESET, row(**WRITE, **READ), row(**B, **R)]
        self.assertEqual(check(overlap)["handshakes"]["r"], 1)
        with self.assertRaisesRegex(ValueError, "sample 2 arvalid: overlapping"):
            check(overlap, single=True)
        with self.assertRaisesRegex(ValueError, "sample 3 wvalid: overlapping"):
            check([RESET, row(**READ), row(**R, wvalid=1, wready=1)], single=True)

    def test_next_offer_stalls_until_response_and_unbounded_wait_is_safe(self):
        rows = [RESET, row(**READ), *[row(arvalid=1)] * 100, row(arvalid=1, **R),
                row(**READ), row(**R)]
        self.assertEqual(check(rows)["longest_stall"]["ar"], 101)
        for unfinished in ([row(awvalid=1)], [row(**READ)], [row(**WRITE)]):
            with self.assertRaisesRegex(ValueError, "unfinished"):
                check([RESET, *unfinished])

    def test_reset_cancels_stalled_and_accepted_beats(self):
        partial = [RESET, row(wvalid=1, awvalid=1, awready=1, **READ)]
        data = check([*partial, ({"rst": 1}, IDLE, IDLE | R)])
        self.assertEqual(data["cancelled"], dict(write=1, read=1))
        self.assertEqual(data["handshakes"]["r"], 0)
        with self.assertRaisesRegex(ValueError, "sample 4 rvalid: no prior"):
            check([*partial, RESET, row(**R)])
        with self.assertRaisesRegex(ValueError, "sample 1 awvalid: remains"):
            check([({"rst": 1}, IDLE | WRITE, None)])

    def test_invalid_encoding_and_reserved_response(self):
        for ch, prefix in (("r", READ), ("b", WRITE)):
            beat = {ch + "resp": 1, ch + "valid": 1}
            rows = [RESET, row(**prefix), row(**beat), row(**beat, **{ch + "ready": 1})]
            with self.assertRaisesRegex(ValueError, f"sample 3 {ch}resp: EXOKAY"):
                check(rows)
            self.assertEqual(check(rows, allow_exokay=True)["responses"][ch]["01"], 1)
        for pin, bad in (("awvalid", -1), ("awready", None), ("awprot", 8)):
            with self.assertRaisesRegex(ValueError, f"sample 2 {pin}: expected"):
                check([RESET, row(**(WRITE | {pin: bad}))])


def netlist():
    ports = {}
    offset = 2
    for direction, fields in (("input", MASTER), ("output", DEVICE)):
        for name, width in fields.items():
            ports[name] = dict(direction=direction, bits=list(range(offset, offset + width)))
            offset += width
    return dict(ports=ports, cells={})


def gate(kind, a, y):
    return dict(type=kind, port_directions=dict(A="input", Y="output"),
                connections=dict(A=[a], Y=[y]))


class Structural(unittest.TestCase):
    def test_alias_and_multiple_combination_stages(self):
        module = netlist()
        pins = module["ports"]
        start = pins["wstrb"]["bits"][3]
        dest = pins["rdata"]["bits"][27]
        for direct in (False, True):
            if direct:
                module["cells"].clear()
                pins["rdata"]["bits"][27] = start
            else:
                module["cells"] = {"g1": gate("$_NOT_", start, 200),
                                   "g2": gate("$_BUF_", 200, dest)}
            with self.assertRaisesRegex(ValueError, r"wstrb\[3\] -> rdata\[27\]"):
                structural(module, master=False)

    def test_registered_cut_constants_and_non_axi_inputs(self):
        module = netlist()
        ports = module["ports"]
        ports["rst"] = dict(direction="input", bits=[300])
        ports["rdata"]["bits"][:2] = ["0", "1"]
        module["cells"] = {
            "first": gate("$_BUF_", ports["awvalid"]["bits"][0], 200),
            "state": gate("$_SDFFE_PP0P_", 200, ports["awready"]["bits"][0]),
            "other": gate("$_NOT_", 300, ports["rvalid"]["bits"][0]),
        }
        self.assertEqual(structural(module, master=False),
                         dict(axi_input_bits=111, axi_output_bits=41, registers=1, paths=0))
        module["cells"]["state"]["type"] = "$_DLATCH_P_"
        with self.assertRaisesRegex(ValueError, "awvalid.*awready"):
            structural(module, master=False)

    def test_wrong_interface_direction_or_width_cannot_pass(self):
        module = netlist()
        with self.assertRaisesRegex(ValueError, "awaddr: expected output"):
            structural(module, master=True)
        module["ports"]["rresp"]["bits"].pop()
        with self.assertRaisesRegex(ValueError, "rresp: expected output width 2"):
            structural(module, master=False)
