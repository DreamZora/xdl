import unittest

from ..contract import BASE, DATA, EXIT, INITIAL
from .oracle import Memory, RESPONSE, cases, request, vectors


class OracleTests(unittest.TestCase):
    def test_changed_image(self):
        with self.assertRaisesRegex(ValueError, "R0 load image"):
            list(cases(INITIAL[:-1]))

    def test_latency_and_effects(self):
        previous = {}
        for case in cases():
            rows, result = vectors(case, previous)
            self.assertEqual([before for _, _, before in rows[1:]],
                             [after for _, after, _ in rows[:-1]])
            previous = rows[-1][1]
            events = [old for pins, _, old in rows if not pins["rst"] and old["retire"]]
            self.assertEqual([e["pc"] for e in events], [c.pc for c in case.commits])
            self.assertEqual(previous["fault"], case.fault)
            if case.cancel in ("request", "response"):
                self.assertEqual(result["data"], [])
                self.assertEqual(result["requests"], int(case.cancel == "response"))
                self.assertEqual(rows[-1][0]["rsp_valid"], 0)
                self.assertEqual(rows[-1][0]["rst"], 1)
                self.assertGreater(result["stalls"][0], 0)
                self.assertEqual(previous, request(BASE, fetch=1))
            elif case.cancel:
                self.assertEqual(result["data"], [("W", DATA, 15, False)])
                self.assertEqual(rows[-1][0]["rsp_valid"], 1)
                self.assertEqual(previous, request(BASE, fetch=1))
            elif case.fault:
                self.assertEqual(previous["pc"], BASE + 4)
                self.assertEqual(len(result["data"]), int(case.fault == 5))
            else:
                self.assertEqual(result["data"][-1], ("W", EXIT, 1, False))
                self.assertEqual(len(result["data"]), sum(bool(c.memory) for c in case.commits))
                self.assertEqual(len(rows), 1 + 5*len(events) + 2*len(result["data"])
                                 + sum(result["stalls"]))
                self.assertEqual(all(result["stalls"]), bool(case.seed))
            if case.name == "sum":
                self.assertEqual(rows[4][1]["rd_data"], BASE)
                self.assertEqual(rows[95][2], request(DATA, write=1, value=15))
                self.assertEqual(rows[95][1], RESPONSE)

    def test_narrow_writes_preserve_other_lanes(self):
        for width in (1, 2):
            for lane in range(0, 4, width):
                with self.subTest(width=width, lane=lane):
                    memory = Memory(next(cases()))
                    mask = ((1 << width)-1) << lane
                    value = (0x80 if width == 1 else 0xABCD) << (8*lane)
                    req = request(DATA+lane, write=1, value=value, mask=mask)
                    self.assertEqual(memory.step(req)["req_ready"], 1)
                    memory.step(RESPONSE)
                    expected = bytearray(INITIAL)
                    expected[256+lane:256+lane+width] = value.to_bytes(4, "little")[lane:lane+width]
                    self.assertEqual(memory.ram[:len(INITIAL)], expected)
                    memory.step(request(DATA+lane, mask=mask))
                    self.assertEqual(memory.step(RESPONSE)["rdata"], value)

    def test_read_response_has_inactive_noise_only_in_wait_mode(self):
        for case in list(cases())[:2]:
            mem = Memory(case)
            for _ in range(6):
                if mem.step(request(DATA+1, mask=2))["req_ready"]:
                    break
            for _ in range(6):
                reply = mem.step(RESPONSE)
                if reply["rsp_valid"]:
                    break
            self.assertEqual(reply["rsp_valid"], 1)
            self.assertEqual(reply["rdata"] & 0xFF00, 0xBE00)
            self.assertEqual(bool(reply["rdata"] & ~0xFF00), bool(case.seed))
            self.assertEqual(mem.events, [("R", DATA+1, 0xBE00, False)])

    def test_invalid_lane_or_address(self):
        for bad in (request(DATA+1, mask=1), request(DATA+1, mask=6),
                    request(DATA, fetch=1, mask=3)):
            with self.assertRaisesRegex(ValueError, "bad transfer"):
                Memory(next(cases())).step(bad)
        memory = Memory(next(cases()))
        original = bytes(memory.ram)
        memory.step(request(BASE-1, write=1, value=0xAA000000, mask=8))
        self.assertEqual(memory.step(RESPONSE)["rsp_error"], 1)
        self.assertEqual(memory.ram, original)

    def test_no_second_write_during_response(self):
        memory = Memory(next(cases()))
        store = request(DATA, write=1, value=1)
        self.assertEqual(memory.step(store)["req_ready"], 1)
        with self.assertRaisesRegex(ValueError, "second request"):
            memory.step(store)
        self.assertEqual(len(memory.events), 1)

    def test_withdraw_or_change_blocked_request(self):
        case = next(c for c in cases() if c.seed)
        for other in (RESPONSE, request(DATA+4)):
            memory = Memory(case)
            self.assertEqual(memory.step(request(DATA))["req_ready"], 0)
            with self.assertRaisesRegex(ValueError, "changed while blocked"):
                memory.step(other)
