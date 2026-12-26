"""Generate ten APB slots and route live interrupt inputs through both wrappers."""
import argparse
from pathlib import Path

from ..interconnect.generate import EXAMPLES
from ..machine.generate import OBSERVE, axi_wrapper
from ..mcu import generate, replay, system
from ..stage5.runner import edit
from . import controller, local

PROFILES = ("irq", "moved", "poll", "poll_moved")
OBSERVED = OBSERVE | dict(mie=32, mip=32, interrupt=1)
LINES = dict(msip="soft.msip", mtip="timebase.mtip", meip="controller.meip")
SLOTS = [
    ("controller", "ApbIrq", {}, dict(meip=1, irq_pending=32, irq_active=32)),
    ("timebase", "ApbMtime", {}, dict(mtip=1)),
    ("soft", "ApbMsip", {}, dict(msip=1)),
]
SOURCES = ("cat(slice(gpio_in & 0, 27, 0), cat(cat(i2c.i2c_irq, spi.spi_irq), "
           "cat(bit_at(gpio_in, 0), uart.uart_irq)))")


def config(name):
    if name not in PROFILES:
        raise ValueError(f"unknown interrupt configuration {name}")
    moved = name.endswith("moved")
    return ("moved" if moved else "full", 0x2000 if moved else 0x1000, name.startswith("poll"))


def materialize(work, name):
    profile, base, polling = config(name)
    sources = {key: (EXAMPLES / folder / f"{key}.xdl").read_text()
               for folder, names in (("rv32", ("IrqCore32", "IrqCsr")),
                                     ("interrupts", ("ApbMtime", "ApbMsip")))
               for key in names}
    sources["CoreAxi"] = axi_wrapper(processor="IrqCore32", observe=OBSERVED,
                                     core_inputs=dict.fromkeys(LINES, 1))
    sources["ApbIrq"] = controller.source(4)
    # AXI4-Lite drops read width. Reject a narrow claim before issuing AR.
    word = "(slice(addr, 31, 2) == CLEAR_WORD)"
    sources["AxiBridge"] = edit((EXAMPLES / "axi_lite/AxiBridge.xdl").read_text(),
                                word + " & !write_en",
                                f"({word} | (slice(addr, 31, 2) == {(base+0x78)//4})) & !write_en")
    return generate.materialize(work, profile, trace=OBSERVED, cpu_sources=sources,
                                firmware_source="devices.S", firmware_options=dict(polling=polling),
                                core_links=LINES, extra_slots=SLOTS,
                                slot_links={"controller": {"sources": SOURCES}})


def project(work, name):
    materialize(work, name)
    profile, _, polling = config(name)
    top, graph, links = system.design(profile)
    top.outputs.update(local.EXTRA, msip=1, mtip=1, meip=1, irq_active=32, irq_pending=32)
    del graph["Core32"]
    graph.update(local.GRAPH)
    graph["CoreAxi"] = dict(graph["CoreAxi"], cpu="IrqCore32")
    graph["Mcu"].update(controller="ApbIrq", timebase="ApbMtime", soft="ApbMsip")
    graph.update(ApbIrq={}, ApbMtime={}, ApbMsip={})
    return replay.verify_project(work, profile, (top, graph, links),
                                 firmware_source="devices.S", firmware_options=dict(polling=polling))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if any(args.directory.iterdir()):
        parser.error("expected an empty directory")
    print(materialize(args.directory, args.profile))
