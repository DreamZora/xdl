"""Bad implementations with unchanged interfaces, plus explicit compiler/lock rejections."""
from dataclasses import dataclass
import json
import shutil

from xumi_tools.project.manifest import ProjectError, resolve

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


LATEST = "storage/Latest.xum"
CAPTURE = "capture/Capture.xum"
FAULTS = {
    "endian": Fault("codec/Pack.xum", "cat(lanes, reading)",
                    "cat(lanes, cat(slice(reading, 7, 0), slice(reading, 15, 8)))"),
    "tag": Fault(LATEST, "next tag = request ? query_slot : tag",
                 "next tag = request ? (query_slot ^ 1) : tag"),
    "mask": Fault("codec/ByteMask.xum", "65535 : 65280", "65535 : 65535"),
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
    Fault("capture/xumi.toml", '"sample.codec" = "../codec/entry.xum"', "").inject(work)
    try:
        resolve(work/"xumi.toml", compiler=command[0])
    except ProjectError as error:
        if error.code != "E_IMPORT" or "sample.codec" not in str(error):
            raise
        got["missing"] = error.code
    else:
        raise ValueError("package borrowed a logical library from its sibling")
    return got


def stale(project, compiler):
    try:
        resolve(project/"xumi.toml", compiler=compiler).verify_lock()
    except ProjectError as error:
        if error.code != "E_LOCK":
            raise
    else:
        raise ValueError("stale lock accepted")


def replay(work, command, rows, *, fault=False, physical=None):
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
            if physical is not None:
                bits = physical[i] if key == "reply_value" else f'{row["expect"][key]:0{width}b}'
                valid = "".join("0" if bit == "x" else "1" for bit in bits)
                if observed != dict(known=int(valid, 2), value=int(bits.replace("x", "0"), 2)):
                    raise ValueError(f"unguarded event {i} {key}: expected {bits} got {observed}")
            if observed["known"] != (1 << width)-1:
                if unknown is None:
                    unknown = dict(event=i, pin=key, known=observed["known"])
                continue
            expected = row["expect"][key]
            if first is None and observed["value"] != expected:
                first = dict(event=i, pin=key, expected=expected, actual=observed["value"])
    return first, unknown


def physical_words(rows):
    """Accumulate real writes from the reference including across resets. No validity gating."""
    data = [["xxxxxxxx", "xxxxxxxx"] for _ in range(8)]
    words = []
    snapshot = "0"*16
    prev = None
    for row in rows:
        p, q = row["inputs"], row["expect"]
        if not p["rst_n"]:
            snapshot = "0"*16
        elif p["host_clk"] and not prev["inputs"]["host_clk"]:
            # Drivers establish query, take and address in the preceding low-level event.
            if any(p[k] != prev["inputs"][k] for k in ("query", "take", "query_slot")):
                raise ValueError("unstable reference query")
            if p["query"] and prev["expect"]["query_ready"]:
                lo, hi = data[p["query_slot"]]
                snapshot = hi+lo
            if q["applied"]:
                for lane, byte in enumerate(q["updated_value"].to_bytes(2, "little")):
                    if q["updated_lanes"] & (1 << lane):
                        data[q["updated_slot"]][lane] = f"{byte:08b}"
        words.append(snapshot)
        prev = row
    return words


def unguarded(work, command, rows, physical):
    Fault(LATEST, "request ? visible : snapshot", "request ? value : snapshot").inject(work)
    stale(work, command[0])
    first, unknown = replay(work, command, rows, fault=True, physical=physical)
    if (unknown != dict(event=20, pin="reply_value", known=0) or
            first != dict(event=183, pin="reply_value", expected=0, actual=0xbeef)):
        raise ValueError(f"unexpected first unknown or stale read: {unknown}, {first}")
    return dict(first_unknown=unknown, first_stale=first,
                unknown_events=sum("x" in word for word in physical), events=len(rows))
