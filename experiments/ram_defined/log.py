"""A second application. Reproduce and detect the permanently disabled log lane."""
from types import SimpleNamespace

from ..round3.scaling import oracle, ports
from ..stage5.runner import edit
from ..stage8b.storage.oracle import word
from . import HERE


def source(lost=False):
    text = (HERE / "ScaleLog.xdl").read_text()
    if lost:
        before, after, _ = oracle.LOG_FAULTS["lost"]
        return edit(text, before, after)
    return text


def images(work):
    for name in ("cold.hex", "log.hex"):
        (work / name).write_bytes((HERE / name).read_bytes())
    return ["--image", "COLD=cold.hex", "--image", "EMPTY=log.hex"]


def case():
    io = ports(4, True)
    inputs = {k: w for k, w in io.inputs.items() if k != "clk"}
    return SimpleNamespace(name="ScaleLog", top=io.name, ports=(inputs, io.outputs),
                           mode="read_old", width=8, depth=16)


def rows(quick=False, lost=False):
    cells = [0] * 16
    state = dict(pending=word(0, 0), location=word(0, 0), data=word(0, 0), history=word(0, 255))
    for original, pipe in zip(oracle.logged(quick), oracle.strip(4, quick), strict=True):
        pins = original["inputs"]
        previous, current = pipe["before"], pipe["after"]
        before = state
        if pins["rst"]:
            read = 0
        else:
            read = cells[pins["peek"]]
            if previous["sent"]:
                addr = previous["slot"]
                for i in range(8):
                    if pins["mask"] & (1 << i) and not (lost and i == 3):
                        cells[addr] = (cells[addr] & ~(1 << i)) | (previous["code"] & (1 << i))
        state = dict(pending=word(current["sent"], 1), location=word(current["slot"], 15),
                     data=word(current["code"], 255), history=word(read, 255))
        if not lost:
            for key, entry in original["after"].items():
                if (entry["value"] ^ state[key]["value"]) & entry["known"]:
                    raise ValueError("invalid replacement for a previously known bit")
        yield dict(inputs=pins, before=before, after=state)
