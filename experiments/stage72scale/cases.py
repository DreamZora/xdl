"""Generate checked workloads. Only the first two banks are exchanged on error."""
from dataclasses import dataclass
import json
from pathlib import Path
from types import SimpleNamespace

from ..n4a.edits import scale as tree
from ..n4b import board as array_board, generate as array
from ..n4b import scale as systems
from ..r6c import board as cpu_board, generate as cpu
from ..r6c.edits import scale as matrix
from ..r8 import generate
from ..r8.hardware import pins
from ..stage5.runner import edit
from ..stage6a.oracle import vectors_text
from ..stage7d.long_session import encode
from ..stage8b.system import IMAGES
from . import boards

# size, charged on success, charged on refusal, expected first exchanged output
LIMITS = {
    "r6c_matrix": (24965, 1048549, 1048592, (14, "before", "dma0")),
    "tree": (110365, 1048567, 1048580, (2, "after", "y0")),
    "n4b_poll": (99, 1039094, 1049580, (2, "after", "y0")),
    "r8_handoff": (155, 1047180, 1053930, (1, "after", "rom0")),
}


@dataclass
class Case:
    work: Path
    msg: dict
    fault: str | None = None

    @property
    def mode(self):
        return "events" if "events" in self.msg else "sim"

    @property
    def vectors(self):
        return self.work / self.msg[self.mode]

    def files(self):
        return {p.name: p.read_text() for p in self.work.glob("*.xdl")} | {
            name: (self.work / name).read_text() for name in self.msg.get("images", {}).values()}


def project(work, top, *, events=False):
    libs = sorted(p.name for p in work.glob("*.xdl") if p.stem != top)
    return dict(version=1, top=f"{top}.xdl", libs=libs, images=IMAGES) | {
        "events" if events else "sim": "run.jsonl"}


def expanded(work, name, size):
    work.mkdir()
    if name == "r8_handoff":
        msg = boards.materialize(work, size)
        case = Case(work, msg, boards.fabric(size, swap=True))
        case.vectors.write_text("".join(boards.vectors(size)))
    elif name == "n4b_poll":
        systems.project(work, size)
        msg = project(work, systems.TOP) | dict(sim="vectors.jsonl")
        case = Case(work, msg, systems.group(systems.TOP, systems.layout(size), swap=True))
        systems.stimulus(work, size, size + 6)
    else:
        if name == "r6c_matrix":
            top = matrix.TOP
            files, _ = matrix.generate(size)
            bad, _ = matrix.generate(size, exchange=True)
            _, vectors = matrix.workload(size)
        elif name == "tree":
            top = tree.TOP
            layout = tree.layout(size, False)
            files = tree.circuit(layout)
            bad = tree.circuit(layout, swap=True)
            _, vectors = tree.stimulus(layout)
        else:
            raise ValueError(name)
        for path, source in files.items():
            (work / path).write_text(source)
        msg = project(work, top) | dict(images={})
        case = Case(work, msg, bad[msg["top"]])
        case.vectors.write_text(vectors)
    return case


def original(work, name):
    work.mkdir()
    if name == "r8":
        generate.materialize(work)
        msg = project(work, generate.TOP, events=True) | dict(images=dict(CODE="code.hex", DATA="data.hex"))
        case = Case(work, msg)
        with case.vectors.open("w") as f:
            for inputs, state in boards.external():
                f.write(encode(dict(inputs=inputs, expect=state)) + "\n")
        rows = [json.loads(r)["expect"] for r in case.vectors.read_text().splitlines()]
        text = "".join("".join(str(row[p]) for p in pins.OUTPUTS) + "\n" for row in rows)
        if pins.inspect(text + "PASS\n") != boards.reference():
            raise ValueError("R8 pin replay reference differs from hardware")
    else:
        if name == "r6c":
            top = cpu.TOP
            cpu.materialize(work, "pipe", "race")
            rows = cpu_board.trace("pipe", "race")
        elif name == "n4b":
            top = array.TOP
            array.materialize(work, "poll")
            rows = array_board.trace("poll")
        else:
            raise ValueError(name)
        case = Case(work, project(work, top))
        case.vectors.write_text(vectors_text(SimpleNamespace(vectors=rows)))
    before = "drive gpio_o = machine.pad_data" if name == "r8" else "drive retire = cpu.retire"
    source = (work / case.msg["top"]).read_text()
    case.fault = edit(source, before, before.replace(" = ", " = !"))
    return case
