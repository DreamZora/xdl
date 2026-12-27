"""Offline pin checks for the six R6b combinations. No generated HDL is read."""
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .. import r5
from ..interrupts import firmware, system
from ..mcu import system as mcu
from ..r5 import ahb, model
from ..rv32.contract import BASE
from ..stage8b import system as storage
from .board import BUSES, LOCAL, platform, trace
from .model import Core

# cycles, retired, all instruction reads, prefetch launches, interrupt entries
EXPECTED = {
    (True, "axi"): (1415, 160, 185, 117, []),
    (True, "ahb"): (1197, 160, 185, 117, []),
    (True, "fast"): (1011, 164, 191, 120, []),
    (False, "axi"): (1406, 166, 180, 107, [339, 581, 776, 971, 1132]),
    (False, "ahb"): (1193, 166, 180, 107, [289, 494, 659, 824, 960]),
    (False, "fast"): (1012, 170, 186, 110, [271, 439, 574, 709, 820]),
}


class Firmware(unittest.TestCase):
    def test_bus_choice_and_exceptions(self):
        with self.assertRaisesRegex(ValueError, "unknown R6b bus"):
            platform("unknown")
        for name in BUSES:
            self.assertIs(type(platform(name).cpu.core), Core)
            with self.assertRaisesRegex(ValueError, "exception 2"):
                trace(bytes(4), name)

    def inspect(self, bus, polling):
        rom = firmware.expected(polling=polling).ljust(1024, b"\0")
        ram = firmware.ram()
        original = trace(rom, bus)
        wrapped = storage._rows(original, SimpleNamespace(rom=rom, final=ram))
        body, scan = wrapped[:len(original)], wrapped[len(original):]
        self.assertEqual(len(scan), 256)
        self.assertEqual(scan[0][2], body[-1][1] | dict(probe_rom=int.from_bytes(rom[:4], "little"),
                                                        probe_ram=1))
        self.assertEqual(body[-1][2]["mem_addr"], firmware.EXIT)
        self.assertEqual(body[-1][2]["retire"], 1)
        self.assertEqual(body[-1][2]["wmask"], 15)
        for pins in [body[-1][1], *(p for _, post, pre in scan for p in (pre, post))]:
            self.assertFalse(any(v for k, v in pins.items()
                                 if k.endswith("valid") or k in ("trap", "retire", "psel", "htrans")))
        self.assertFalse(LOCAL.intersection(body[0][1]))
        self.assertEqual("m1_arvalid" in body[0][0], bus == "axi")
        self.assertEqual("m1_arready" in body[0][1], bus == "axi")
        if bus == "axi":
            done, stores = r5.axi(body), r5.axi_stores(body)
        else:
            done, stores = ahb.decode(body)
        retired = fetched = launches = redirects = 0
        entries, causes = [], []
        for n, (_, post, pre) in enumerate(body[1:], 2):
            # The first observable main-bus address follows local acceptance.
            if bus == "axi":
                sent = post["m0_arvalid"] and post["m0_arprot"] == 4
                address = post["m0_araddr"]
            else:
                sent = post["htrans"] and post["hprot"] == 2
                address = post["haddr"]
                if post["s0_rvalid"] and post["s0_rready"]:
                    self.assertEqual(post["hready"], int(bus == "fast"))
                    if bus == "fast":
                        self.assertEqual(post["hrdata"], post["s0_rdata"])
            if sent:
                self.assertIn(address, range(BASE, BASE+1024, 4))
                fetched += 1
            if pre["interrupt"]:
                entries.append(n)
                causes.append(post["mcause"])
                self.assertEqual(post["mepc"], pre["pc"])
            if pre["retire"]:
                retired += 1
                if sent:
                    self.assertEqual(address, pre["pc"]+4)
                    self.assertFalse(pre["wmask"] or pre["rmask"])
                    launches += 1
                    redirects += address != pre["next_pc"]
        self.assertEqual((len(body), retired, fetched, launches, entries), EXPECTED[polling, bus])
        self.assertEqual(fetched, sum(r[0] == "F" for r in done.values()))
        self.assertEqual(fetched-retired, redirects)
        self.assertEqual(causes, [] if polling else [0x80000000 | i for i in (11, 11, 11, 3, 7)])
        self.assertEqual(len(stores), 12)
        trace_data = r5.capture(body, done, stores, rom=rom, ram=ram)
        self.assertEqual(trace_data.tx, (65,))
        return trace_data

    def test_firmware_independent_of_old_processors(self):
        # The inherited boards allocate old CPU objects in their constructors.
        # Make those inert: any read, observation or step through them must fail.
        with ExitStack() as stack:
            for module in (mcu, system, model):
                stack.enter_context(patch.object(module, "Processor", lambda _: object()))
            for polling in (True, False):
                axi, ahb_reg, fast = [self.inspect(bus, polling) for bus in BUSES]
                r5.compare(axi, ahb_reg)
                with self.assertRaisesRegex(ValueError, "event 80:"):
                    r5.compare(axi, fast)
                for capture, value in ((axi, 3), (ahb_reg, 3), (fast, 2)):
                    self.assertEqual(capture.events[79].payload, ("R", 0x1074, 0, value, 0, None))
                self.assertEqual(len(fast.events), len(axi.events)+12)
