"""Handwritten pin sequences independent of the MCU generator and firmware."""
import unittest

from .ahb import decode

PC, LOG, CLAIM = 0x80000000, 0x8000042c, 0x1078
INSN = 0x12340537


def sequence(*, fast=False, waits=0):
    idle = dict(htrans=0, hresp=0, hready=1, hburst=0, hmastlock=0, psel=0, penable=0)
    idle.update({f"s{port}_{ch}valid": 0 for port in range(3) for ch in ("ar", "aw", "w", "r", "b")})
    phases = []

    def address(addr, *, write=0, prot=3):
        phases.append(dict(htrans=2, hsize=2, haddr=addr, hwrite=write, hprot=prot))

    def reply(word=None, **signals):
        response = dict(hwdata=0x5a) if word is None else dict(hrdata=word)
        if fast:
            phases.append(response | signals)
        else:
            phases.append(dict(response, hready=0, hrdata=0xdeadbeef) | signals)
            phases.append(response)

    address(PC, prot=2)
    phases.append(dict(hready=0, s0_arvalid=1, s0_arready=1, s0_araddr=PC, s0_arprot=4))
    reply(INSN, s0_rvalid=1, s0_rready=1, s0_rdata=INSN, s0_rresp=0)
    address(LOG, write=1)
    phases.append(dict(hready=0, hwdata=0x5a, s1_awvalid=1, s1_awready=1, s1_awaddr=LOG,
                       s1_awprot=0, s1_wvalid=1, s1_wready=1, s1_wstrb=15, s1_wdata=0x5a))
    reply(s1_bvalid=1, s1_bready=1, s1_bresp=0)
    address(CLAIM)
    phases.append(dict(hready=0, s2_arvalid=1, s2_arready=1, s2_araddr=CLAIM, s2_arprot=0))
    phases.append(dict(hready=0))
    setup = dict(hready=0, psel=1, paddr=CLAIM, pwrite=0, pstrb=0, pwdata=0, pprot=0)
    phases.append(setup)
    for _ in range(waits):
        phases.append(dict(setup, penable=1, pready=0, prdata=123, pslverr=1))
    phases.append(dict(setup, penable=1, pready=1, prdata=1, pslverr=0))
    reply(1, s2_rvalid=1, s2_rready=1, s2_rdata=1, s2_rresp=0)

    rows = [({"rst": 1}, idle, None)]
    for phase in phases:
        rows.append(({"rst": 0}, idle, idle | phase))
    return rows


class Decode(unittest.TestCase):
    def test_both_return_paths_and_apb_waits(self):
        for fast in (False, True):
            for waits in (0, 1, 7):
                rows = sequence(fast=fast, waits=waits)
                done, writes = decode(rows)
                samples = [4, 7, 13+waits] if fast else [5, 9, 16+waits]
                self.assertEqual(list(done), samples)
                self.assertEqual(list(done.values()), [
                    ("F", PC, 0, INSN, 0), ("W", LOG, 15, 0x5a, 0), ("R", CLAIM, 0, 1, 0)])
                self.assertEqual(writes, {6 if fast else 7: (LOG, 15, 0x5a)})

    def test_single_pin_faults_report_first_bad_sample(self):
        for n, field, wrong in (
            (2, "haddr", PC+1), (2, "hprot", 3), (2, "hsize", 1), (2, "htrans", 3),
            (2, "hburst", 1), (2, "hmastlock", 1), (2, "s1_arvalid", 1),
            (3, "htrans", 2), (3, "s0_arvalid", 0), (3, "s0_araddr", PC+4),
            (3, "s0_arprot", 0), (3, "hready", 1), (4, "s0_rresp", 2),
            (4, "s0_rready", 0), (4, "s1_awvalid", 1), (5, "hresp", 1),
            (5, "hrdata", INSN+4), (5, "hready", 0), (7, "s1_wstrb", 7),
            (7, "s1_wvalid", 0), (7, "s1_wdata", 0), (8, "hwdata", 1),
            (8, "s1_bresp", 2), (8, "s1_wvalid", 1), (11, "s2_araddr", CLAIM+4),
            (12, "psel", 1), (13, "penable", 1), (14, "paddr", CLAIM+4),
            (14, "pstrb", 1), (14, "pslverr", 1), (15, "psel", 1),
            (15, "s2_rdata", 0), (16, "hrdata", 0),
        ):
            rows = sequence()
            rows[n-1][2][field] = wrong
            with self.subTest(sample=n, field=field), self.assertRaisesRegex(
                    ValueError, f"sample {n} {field}:"):
                decode(rows)

    def test_truncated_access_is_not_a_completion(self):
        for count in (2, 3, 4, 7, 8, 13, 14, 15):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, f"sample {count}: unfinished"):
                decode(sequence()[:count])

    def test_no_mixed_return_path(self):
        rows = sequence()
        rows[7][2]["hready"] = 1  # Retiming only the store would hide an early reply.
        with self.assertRaisesRegex(ValueError, "sample 8 hready"):
            decode(rows)


class Devices(unittest.TestCase):
    @staticmethod
    def run_rows(fast=False):
        # Only assemble observed pins here. No bus schedule from the system
        # generator is consulted by either decoder.
        from ..interrupts import firmware
        from .model import trace

        original = trace(firmware.expected(polling=True), fast=fast)
        rows = []
        for n, (inputs, post, pre) in enumerate(original):
            response = original[n+1][0] if n+1 < len(original) else original[0][0]
            reply = {k: v for k, v in response.items() if k.startswith(("s0_", "s1_"))}
            external = {k: v for k, v in inputs.items() if k not in reply}
            before = pre | {k: inputs[k] for k in reply}
            rows.append((external, post | reply, before if n else None))
        return rows, firmware.ram()

    def test_fast_path_keeps_the_additional_poll(self):
        from .ahb import device_audit

        for fast in (False, True):
            rows, ram = self.run_rows(fast)
            report = device_audit(rows, ram)
            self.assertEqual(report["devices"]["polls"], 3 if fast else 2)
            self.assertEqual(report["ports"]["s2"], 22 if fast else 21)
            self.assertEqual(report["ports"]["s1"], 12)

    def test_read_clear_and_local_timer_first_difference(self):
        from .ahb import device_audit

        rows, ram = self.run_rows()
        for n, field in ((230, "mtip"), (454, "irq_active"), (502, "uart_irq"), (555, "irq_active")):
            broken = rows.copy()
            inputs, post, pre = broken[n-1]
            broken[n-1] = inputs, post | {field: post[field] ^ 1}, pre
            with self.subTest(n=n, field=field), self.assertRaisesRegex(ValueError, f"sample {n} {field}"):
                device_audit(broken, ram)
