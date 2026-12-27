import unittest

from ...interconnect.model import DEVICE, MASTER
from ...mcu.audit import ROM
from .. import CMD, STATUS
from .transfers import decode


def _fetch(target, trap=0, payload=11):
    """One overlapped F, stalled once on AR. The projection need not retire it."""
    idle = dict.fromkeys(CMD | STATUS, 0)
    for port in ("m0_", "cfg_"):
        idle.update({port+k: 0 for k in MASTER | DEVICE})
    idle.update(cfg_awready=1, cfg_wready=1, cfg_arready=1, retire=0, trap=0,
                local_req_ready=1, local_req_valid=0, local_rsp_ready=0,
                local_rsp_valid=0, local_rsp_error=0)
    issue = dict(idle, retire=1, pc=ROM, next_pc=target, insn=0x6f, local_req_valid=1,
                 local_addr=ROM+4, local_fetch=1, local_write_en=0, local_size_code=2,
                 local_strb=15, local_req_data=0)
    busy = dict(idle, local_req_ready=0, local_rsp_ready=1)
    stalled = dict(busy, trap=trap, interrupt=trap, m0_arvalid=1, m0_araddr=ROM+4, m0_arprot=4)
    accepted = dict(stalled, trap=0, interrupt=0, m0_arready=1)
    reply = dict(busy, m0_rvalid=1, m0_rdata=payload, m0_rready=1, local_rsp_valid=1,
                 local_rsp_data=payload)
    views = [None, issue, stalled, accepted, reply, idle]
    return [(dict(rst=int(i == 0)), views[i+1], views[i]) for i in range(5)]


class TransferTest(unittest.TestCase):
    rom = bytes(4) + (11).to_bytes(4, "little")

    def test_project(self):
        useful, report = decode(_fetch(ROM+4), self.rom)
        self.assertEqual(useful, {5: ("F", ROM+4, 0, 11, 0)})
        self.assertEqual(report["overlap"], 1)
        for redirect, trap in ((8, 0), (4, 1), (8, 1)):
            useful, report = decode(_fetch(ROM+redirect, trap), self.rom)
            self.assertFalse(useful)
            self.assertEqual(report["discarded"], 1)
            self.assertEqual(report["killed_by_irq"], trap)

    def test_discarded_data_checked(self):
        with self.assertRaisesRegex(ValueError, "ROM"):
            decode(_fetch(ROM+8, payload=12), self.rom)

    def test_faults(self):
        for sample, pin, value in ((2, "local_addr", ROM), (3, "m0_araddr", ROM),
                                   (3, "start", 1), (4, "local_rsp_ready", 0),
                                   (5, "local_rsp_data", 0), (5, "m0_rresp", 2)):
            rows = _fetch(ROM+4)
            rows[sample-1][2][pin] = value
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                decode(rows, self.rom)
