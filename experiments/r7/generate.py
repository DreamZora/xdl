"""Add a cache between the original pipeline and bridge, without changing either."""
import json
from pathlib import Path
from struct import pack_into, unpack_from

from ..interconnect.generate import instance, ports
from ..mcu import replay
from ..r6c import firmware as fw, generate as soc
from ..stage5.runner import edit
from ..stage7d.measure import digest
from ..stage8b.system import image_text, IMAGES
from . import ARCHIVED_SOURCES, DEVICE, GRAPH, HOST, SOURCES

ROOT = Path(__file__).resolve().parents[2]
MODES = ("off", "i", "buffers", "handoff")
NEGATIVE = ("stale-dma", "stale-cpu")
LOWER = {"lower_"+k: v for k, v in soc.LOCAL.items()}
OLD_SOURCE = 0xdeadbeef
NEW_SOURCE = 0xc0804000


def _jump(delta):
    """Encode jal x0, delta for the trampoline at an otherwise unused ROM offset."""
    imm = delta & 0x1fffff
    return ((imm >> 20) << 31 | (imm & 0x7fe) << 20 | (imm & 0x800) << 9 |
            (imm & 0xff000) | 0x6f)


def image(profile):
    rom = bytearray(fw.image(profile))
    cave = 0x300
    if unpack_from("<I", rom, 4)[0] != 0x800044b7 or any(rom[cave:cave+20]):
        raise ValueError("changed ROM layout")
    pack_into("<I", rom, 4, _jump(cave-4))
    # lui s1,0x80004; lui t0,0xc0804; sw t0,64(s1); lw t0,512(s1); j +8 (from base)
    pack_into("<5I", rom, cave, 0x800044b7, 0xc08042b7, 0x0454a023, 0x2004a283, _jump(8-cave-16))
    return bytes(rom)


def data():
    ram = bytearray(fw.data())
    pack_into("<I", ram, fw.SRC-fw.DATA, OLD_SOURCE)
    return bytes(ram)


def config(mode):
    if mode not in MODES + NEGATIVE:
        raise ValueError(f"unknown cache configuration {mode}")
    return dict(i_on=int(mode != "off"), d_on=int(mode not in ("off", "i")),
                cache_dma=int(mode in ("handoff", *NEGATIVE)))


def source(mode):
    top = soc.top_source("pipe")
    if mode == "off":
        return top
    for pin in DEVICE:
        top = top.replace(f"bridge.{pin}", f"cache.{pin}")
    command = "(cpu.addr == 8204) & cpu.write_en"
    inputs = {k: str(v) for k, v in config(mode).items()}
    inputs["clean"] = "0" if mode == "stale-dma" else command + " & (cpu.wdata == 1)"
    inputs["invalidate"] = "0" if mode == "stale-cpu" else command + " & (cpu.wdata == 2)"
    inputs.update({p: "cpu."+("wdata" if p == "req_data" else p) for p in HOST})
    inputs.update({"m_"+p: "bridge."+p for p in DEVICE})
    lower = {p: f"cache.m_{p}" for p in HOST} | dict(size_code="2", strb="15")
    for pin, signal in lower.items():
        old = "cpu."+("wdata" if pin == "req_data" else pin)
        top = edit(top, f"            {pin} = {old},", f"            {pin} = {signal},")
    lower.update({p: f"bridge.{p}" for p in DEVICE})
    marker = "        inst bridge = AxiBridge("
    top = edit(top, marker, instance("cache", "WordCache", inputs)+"\n"+marker)
    marker = "    out local_req_valid: bit,"
    top = edit(top, marker, ports([("", "out", LOWER)])+",\n"+marker)
    probes = "\n".join(f"        drive lower_{k} = {v}" for k, v in lower.items())
    return edit(top, "        drive local_req_valid", probes+"\n        drive local_req_valid")


def materialize(work, mode, profile, *, source_root=ROOT):
    """The no-cache branch retains the exact R6c netlist with R7's same images."""
    config(mode)
    examples = source_root / "examples"
    interface, graph, _ = soc.materialize(work, "pipe", profile, examples=examples)
    suffix = soc.source_suffix(examples)
    if mode != "off":
        (work/f"{soc.TOP}{suffix}").write_text(source(mode))
        for file in ARCHIVED_SOURCES if examples == soc.EXAMPLES else SOURCES:
            path = source_root/file
            (work/path.name).write_bytes(path.read_bytes())
        graph[soc.TOP]["cache"] = "WordCache"
        graph.update(GRAPH)
        interface.outputs = interface.outputs | LOWER
    args = replay.command(work, soc.TOP, suffix=suffix)
    for key, blob in (("CODE", image(profile)), ("DATA", data())):
        (work/IMAGES[key]).write_text(image_text(blob))
        args.extend(["--image", f"{key}={IMAGES[key]}"])
    manifest = work/"project.json"
    info = json.loads(manifest.read_bytes())
    info.update(cache=mode, sources=replay.files(work, suffix=suffix),
                libraries=sorted(p.stem for p in work.glob("*" + suffix) if p.stem != soc.TOP),
                images={k: dict(path=p, sha256=digest(work/p)) for k, p in IMAGES.items()})
    manifest.write_text(json.dumps(info, indent=2, sort_keys=True)+"\n")
    return interface, graph, args
