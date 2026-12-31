"""Embed ordinary Xumi storage beside each unmodified R4c and R6a.2 MCU."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from struct import iter_unpack
from types import SimpleNamespace

from ...interconnect.generate import EXAMPLES, FORWARD, REVERSE, instance, ports
from ...interrupts import generate
from ...mcu import replay
from ...stage6a.oracle import vectors_text
from .. import mcu

TARGETS = {"s0": ("boot", "BootRom"), "s1": ("scratch", "ScratchRam")}
REPLIES = {f"{bus}_{pin}": f"{name}.{pin}"
           for bus, (name, _) in TARGETS.items() for pin in REVERSE}
PROBES = {"probe_rom": "boot.probe", "probe_ram": "scratch.probe"}
SCAN = dict(scan=1, scan_addr=8)
IMAGES = dict(CODE="code.hex", DATA="data.hex")


@dataclass
class Case:
    stage: str
    profile: str
    samples: int
    ports: SimpleNamespace
    graph: dict
    args: list[str]
    reference: mcu.Case
    record: dict

    @property
    def rows(self):
        return self.ports.vectors


def _wrapper(board, graph):
    external = {k: v for k, v in board.inputs.items() if k not in REPLIES}
    outputs = board.outputs | {k: board.inputs[k] for k in REPLIES} | dict.fromkeys(PROBES, 32)
    top = SimpleNamespace(name="NativeMcu", inputs=external | SCAN, outputs=outputs,
                          domains=board.domains, latch=None)
    inputs = {k: v for k, v in top.inputs.items() if k != "clk"}
    bindings = {k: k for k in external if k not in ("clk", "rst")}
    lines = [f"module {top.name}(", "    in clk: clock,",
             ports([("", "in", inputs), ("", "out", outputs)]), ") {",
             "    sync rising(clk) reset high(rst) {",
             instance("board", board.name, bindings | REPLIES)]
    graph[top.name] = {"board": board.name}
    for bus, (name, unit) in TARGETS.items():
        request = {k: f"board.{bus}_{k}" for k in FORWARD}
        lines.append(instance(name, unit, request | {k: k for k in SCAN}))
        graph[top.name][name] = unit
        graph[unit] = {}
    drivers = {k: f"board.{k}" for k in board.outputs} | REPLIES | PROBES
    lines.extend(f"        drive {k} = {src}" for k, src in drivers.items())
    return top, "\n".join([*lines, "    }", "}", ""])


def words(raw):
    return [word for word, in iter_unpack("<I", raw)]


def _rows(original, reference):
    # The old model drives the responses for cycle N before its edge. These
    # become observable outputs in the native top, stable from edge N-1.
    def replies(pins):
        return {k: pins[k] for k in REPLIES}

    def inputs(pins):
        return {k: pins[k] for k in pins if k not in REPLIES}

    idle = replies(original[0][0])
    probes = dict.fromkeys(PROBES, 0)
    rows = []
    for i, (pins, after, before) in enumerate(original):
        response = replies(original[i+1][0]) if i+1 < len(original) else idle
        rows.append((dict(inputs(pins), scan=0, scan_addr=0), after | response | probes,
                     before | replies(pins) | probes if i else None))
    # Both original runs finish drained. Hold external pins steady and assert
    # reset so the core makes no further progress during the complete scan.
    scan = dict(inputs(original[0][0]), scan=1)
    if dict(inputs(original[-1][0]), rst=1, scan=1) != scan:
        raise ValueError("non-idle final stimulus")
    last = rows[-1][1]
    for i, (rom, ram) in enumerate(zip(words(reference.rom), words(reference.final), strict=True)):
        probe = dict(probe_rom=rom, probe_ram=ram)
        rows.append((dict(scan, scan_addr=i), rows[0][1] | probe, last | probe))
        last = rows[0][1]
    return rows


def image_text(raw):
    return "".join(f"{word:08x}\n" for word in words(raw))


def prepare(work: Path, stage, profile, *, rebuild=False):
    """Write a self-contained native project into an empty directory."""
    if any(work.iterdir()):
        raise ValueError("expected an empty work directory")
    ref = mcu.golden(stage, profile, work=work/"fw" if rebuild else None)
    mcu.replay(ref)
    report = json.loads((mcu.ARCHIVE / mcu.REPORTS[stage]).read_text())["projects"][profile]
    program = ref.rom[:report["firmware"]["image_bytes"]]
    if stage == "r4c":
        reboot = profile == "reboot"
        name = "full" if reboot else profile
        board, graph, _ = replay.project(work, name)
        original = mcu.board.trace(name, program, reboot=reboot)
    else:
        board, graph, _ = generate.project(work, profile)
        original = mcu.irq.trace(program, ref.io_base)
    manifest = (work / "project.json").read_bytes()
    if (sha256(manifest).hexdigest() != report["manifest_sha256"]
            or replay.files(work) != report["sources"]):
        raise ValueError(f"{stage}/{profile}: original project drift")
    top, source = _wrapper(board, graph)
    (work / f"{top.name}.xdl").write_text(source)
    for _, unit in TARGETS.values():
        path = EXAMPLES / "storage" / "mcu" / f"{unit}.xdl"
        (work / path.name).write_bytes(path.read_bytes())
    args = replay.command(work, top.name)
    for symbol, data in (("CODE", ref.rom), ("DATA", ref.ram)):
        (work / IMAGES[symbol]).write_text(image_text(data))
        args.extend(["--image", f"{symbol}={IMAGES[symbol]}"])
    top.vectors = _rows(original, ref)
    (work / "vectors.jsonl").write_text(vectors_text(top))
    return Case(stage, profile, ref.samples, top, graph, args, ref, report)
