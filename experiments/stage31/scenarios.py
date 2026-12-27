"""Bad implementations with unchanged interfaces, plus explicit compiler/lock rejections."""
from dataclasses import dataclass
import json
import shutil

from xdl_tools.project.manifest import ProjectError, resolve

from ..stage5.runner import edit
from ..syntax.verify_rtl import run, ToolFailure
from . import OUTPUTS, PROJECT
from .coverage import encoded


@dataclass(frozen=True)
class Fault:
    path: str
    original: str
    change: str

    def inject(self, work):
        shutil.copytree(PROJECT, work)
        file = work/self.path
        file.write_text(edit(file.read_text(), self.original, self.change))


LATEST = "storage/Latest.xdl"
CAPTURE = "capture/Capture.xdl"
FAULTS = {
    "endian": Fault("codec/Pack.xdl", "cat(lanes, reading)",
                    "cat(lanes, cat(slice(reading, 7, 0), slice(reading, 15, 8)))"),
    "tag": Fault(LATEST, "next tag = request ? query_slot : tag",
                 "next tag = request ? (query_slot ^ 1) : tag"),
    "mask": Fault("codec/ByteMask.xdl", "65535 : 65280", "65535 : 65535"),
    "dequeue": Fault(CAPTURE, "accept samples(enable)", "accept samples(1)"),
    "collision": Fault(LATEST, "request ? visible : snapshot",
                       "request ? ((update & (query_slot == index)) ? incoming.reading : visible) : snapshot"),
}
NEGATIVE = {
    "read_old": (Fault(LATEST, "read_now(cells, query_slot)", "read_old(cells, query_slot, request)"),
                 "E_RAM", "SampleHub.bank"),
    "bypass": (Fault(CAPTURE, "samples.valid & enable", "samples.valid & sample_valid"),
               "E_CDC", "SampleHub.ingress")
}


def reject(base, command):
    got = {}
    for name, (fault, code, instance) in NEGATIVE.items():
        work = base/name
        fault.inject(work)
        try:
            run(work, *command, "--emit", "sv")
        except ToolFailure as error:
            message = str(error).splitlines()[1]
            if code not in message or instance not in message or error.code != 1:
                raise
            got[name] = message
        else:
            raise ValueError(f"accepted {name}")
    work = base/"missing"
    Fault("capture/xdl.toml", '"sample.codec" = "../codec/entry.xdl"', "").inject(work)
    try:
        resolve(work/"xdl.toml", compiler=command[0])
    except ProjectError as error:
        if error.code != "E_IMPORT" or "sample.codec" not in str(error):
            raise
        got["missing"] = error.code
    else:
        raise ValueError("package borrowed a logical library from its sibling")
    return got


def stale(project, compiler):
    try:
        resolve(project/"xdl.toml", compiler=compiler).verify_lock()
    except ProjectError as error:
        if error.code != "E_LOCK":
            raise
    else:
        raise ValueError("stale lock accepted")


def replay(work, command, rows, *, fault=False):
    """Observe all bits explicitly. A zero data value alone cannot hide uninitialized RAM."""
    inputs = [dict(inputs=r["inputs"]) for r in rows] if fault else rows
    (work/"events.jsonl").write_text(encoded(inputs))
    text = run(work, *command, "--events", "events.jsonl", "--batch-size", "64", "--known-bits")
    lines = text.splitlines()
    if len(lines) != len(rows)+1 or json.loads(lines[-1]) != dict(
            status="ok", engine="interpreter", events=len(rows), checked=0 if fault else len(rows)):
        raise ValueError("incomplete interpreter run")
    first = unknown = None
    for i, row in enumerate(rows):
        record = json.loads(lines[i])
        pins = record["after"]
        if record["event"] != i+1 or pins.keys() != OUTPUTS.keys():
            raise ValueError(f"event {i} incomplete")
        for key, width in OUTPUTS.items():
            observed = pins[key]
            if observed["known"] != (1 << width)-1:
                if unknown is None:
                    unknown = dict(event=i, pin=key, known=observed["known"])
                continue
            expected = row["expect"][key]
            if first is None and observed["value"] != expected:
                first = dict(event=i, pin=key, expected=expected, actual=observed["value"])
    return first, unknown


def unguarded(work, command, rows):
    Fault(LATEST, "request ? visible : snapshot", "request ? value : snapshot").inject(work)
    stale(work, command[0])
    _, unknown = replay(work, command, rows, fault=True)
    if unknown != dict(event=20, pin="reply_value", known=0):
        raise ValueError(f"first unguarded read was {unknown}")
    return unknown
