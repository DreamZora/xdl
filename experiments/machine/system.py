"""Run the trap image in a single-master workload on the R4c board."""
from collections import deque

from ..interconnect.model import MASTER
from ..mcu import i2c, spi, system, uart
from ..mcu.firmware import EXIT
from . import csr
from .core import Processor


def trace(image, io_base=0x1000):
    if io_base not in (0x1000, 0x2000) or not 0 < len(image) <= 1024:
        raise ValueError("expected a 1 KiB ROM or smaller and a supported peripheral page")
    board = system.Board("full" if io_base == 0x1000 else "moved")
    board.cpu = Processor(io_base)
    mem = system.Memory(image)
    serial = [spi.Peer(), i2c.Peer()]
    idle = system.lines("m1_", dict.fromkeys(MASTER, 0))
    rx, rows = deque(), []
    for n in range(1, 8001):
        inputs = idle | mem.inputs() | dict(rst=int(n == 1), gpio_in=0x35,
                                            rx=rx.popleft() if rx else 1)
        for peer in serial:
            inputs.update(peer.inputs())
        row = board.step(inputs)
        rows.append(row)
        _, after, pre = row
        if n == 1:
            continue
        mem.step(pre)
        for peer in serial:
            peer.step(after)
        if pre["penable"] and pre["pwrite"] and pre["paddr"] == io_base:
            rx.extend([1]*16 + uart.frame(0x5a))
        if pre["fault"] or after["wd_reset"]:
            raise ValueError(f"sample {n}: unexpected external stop or watchdog")
        if pre["retire"] and pre["wmask"] and pre["mem_addr"] == EXIT:
            if pre["mem_data"] != 1 or mem.reply:
                raise ValueError(f"sample {n}: failed exit {pre['mem_data']} or pending reply")
            return rows
    raise ValueError("no committed exit within 8000 samples")


def poll_rows(image):
    # Freeze the old core's entire schedule, including the second master's
    # traffic. No new observations may change during the polling program.
    extra = dict(trap=0, csr_read=0, csr_write=0, **csr.RESET)
    return [(ins, after | extra, before | extra)
            for ins, after, before in system.trace("full", image)]
