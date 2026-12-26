"""Switch interrupt dispatch and IO pages, then return to synchronous traps."""
from pathlib import Path
from tempfile import TemporaryDirectory

from ..interconnect.edits import vectors
from ..machine import restore
from ..mcu.edits import CLOCK
from . import firmware, generate, system

ORDER = ("traps", "irq", "poll", "poll_moved", "moved", "poll_moved", "poll", "irq", "traps")


def snapshot(name):
    if name == "traps":
        return restore.snapshot(name)
    _, base, polling = generate.config(name)
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        _, graph, _ = generate.project(path, name)
        image, info = firmware.build(path / "firmware", base, polling=polling)
        rows = system.trace(image, base)
        files = {p.name: p.read_text() for p in path.glob("*.xdl")}
    files.update({"read.jsonl": vectors(rows), "board.xdlt": CLOCK})
    return files, set(graph), len(rows), info["elf_sha256"]


def expected(previous, name, active):
    if previous is None:
        return active
    wrappers = {"CoreAxi", "CoreFabric", "Mcu"}
    if "traps" in (previous, name):
        extra = ({"MachineCore32", "MachineCsr"} if name == "traps" else
                 {"IrqCore32", "IrqCsr", "ApbIrq", "ApbMsip", "ApbMtime"})
        return wrappers | extra | {"AxiBridge$CLEAR_WORD$1025"}
    base = generate.config(name)[1]
    if base != generate.config(previous)[1]:
        return wrappers | {"Fabric", f"AxiBridge$CLEAR_WORD${base//4+1}"}
    return set()


if __name__ == "__main__":
    restore.main(__doc__, ORDER, build=snapshot, invalidated=expected, same_firmware=())
