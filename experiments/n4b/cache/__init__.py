"""Keep the N4b board and command ABI. Change only the CPU/bridge boundary."""
import json
from struct import pack_into, unpack_from

from ...interconnect.generate import instance, ports
from ...mcu import replay
from ...n4a import layout
from ...r7 import ARCHIVED_SOURCES, DEVICE, GRAPH, HOST
from ...r7.generate import _jump
from ...stage5.runner import edit
from ...stage7d.measure import digest
from ...stage8b.system import IMAGES, image_text
from ...example_history import ROOT
from .. import firmware, generate

MODES = ("buffers", "handoff")
FAULTS = ("stale-dma", "stale-cpu")
LOWER = {"lower_"+k: v for k, v in (HOST | DEVICE).items()}


def program(profile):
    """Jump to a free ROM range once per job, before the original retry label."""
    image = bytearray(firmware.image(profile))
    site = 0x48 if profile.startswith("irq") else 0x2c
    cave = 0x300
    if unpack_from("<I", image, site)[0] != 0x70092d03 or any(image[cave:cave+24]):
        raise ValueError("firmware or extension area changed")
    # lw s10,0x700(s2) ; lw t4,0x40(s2) ; xori t4,t4,-1 ;
    # sw t4,0x40(s2) ; lw t4,0x200(s2) ; jal zero,return
    pack_into("<I", image, site, _jump(cave-site))
    pack_into("<6I", image, cave, 0x70092d03, 0x04092e83, 0xfffece93, 0x05d92023, 0x20092e83,
              _jump(site+4-cave-20))
    return bytes(image)


def initial():
    image = bytearray(layout.initial())
    for base in (0, layout.STRIDE):
        for i in range(base+64, base+68):
            image[i] ^= 255
    return bytes(image)


def cached_source():
    """Use page bits 10:4 within each job. Reserve exit, scratch and out-of-page traffic."""
    source = (ROOT/ARCHIVED_SOURCES[0]).read_text()
    old = source[source.index("        // The last data line"):source.index("        let cached =")]
    return edit(source, old, """        let page = slice(addr, 10, 4)
        let shared = (!(page < 4) & (page < 25)) | (!(page < 32) & (page < 76))
                   | (!(page < 80) & (page < 91))
        let ram_area = (slice(addr, 31, 12) == 524292) & (page != 0) & (page < 112)
""")


def top(mode):
    if mode not in MODES + FAULTS:
        raise ValueError(f"unknown mode {mode}")
    source = generate.top_source()
    for key in DEVICE:
        source = source.replace("bridge."+key, "cache."+key)
    host = {p: "cpu."+("wdata" if p == "req_data" else p) for p in HOST}
    downstream = {p: "cache.m_"+p for p in HOST}
    upstream = {p: "bridge."+p for p in DEVICE}
    for pin, wire in (downstream | dict(size_code="2", strb="15")).items():
        signal = host.get(pin, "cpu."+pin)
        source = edit(source, f"            {pin} = {signal},", f"            {pin} = {wire},")
    cfg = dict(i_on="0", d_on="1", cache_dma=str(int(mode != "buffers")))
    for pin, word, fault in (("clean", 1, "stale-dma"), ("invalidate", 2, "stale-cpu")):
        cfg[pin] = "0" if mode in ("buffers", fault) else (
            f"cpu.write_en & (cpu.addr == 8192) & (cpu.wdata == {word})")
    cache = instance("cache", "WordCache", cfg | host | {"m_"+k: v for k, v in upstream.items()})
    marker = "        inst bridge = AxiBridge("
    source = edit(source, marker, cache+"\n"+marker)
    marker = "    out local_req_valid: bit,"
    source = edit(source, marker, ports([("", "out", LOWER)])+",\n"+marker)
    wires = "\n".join(f"        drive lower_{k} = {v}" for k, v in (downstream | upstream).items())
    return edit(source, "        drive local_req_valid", wires+"\n        drive local_req_valid")


def prepare(work, mode, profile):
    design, graph, _ = generate.materialize(work, profile)
    (work/f"{generate.TOP}.xdl").write_text(top(mode))
    (work/"WordCache.xdl").write_text(cached_source())
    (work/"CacheLine.xdl").write_bytes((ROOT/ARCHIVED_SOURCES[1]).read_bytes())
    graph[generate.TOP]["cache"] = "WordCache"
    graph.update(GRAPH)
    design.outputs = design.outputs | LOWER
    args = replay.command(work, generate.TOP)
    for name, contents in (("CODE", program(profile)), ("DATA", initial())):
        (work/IMAGES[name]).write_text(image_text(contents))
        args.extend(["--image", name+"="+IMAGES[name]])
    manifest = work/"project.json"
    meta = json.loads(manifest.read_bytes())
    meta.update(cache=mode, sources=replay.files(work),
                libraries=sorted(p.stem for p in work.glob("*.xdl") if p.stem != generate.TOP),
                images={k: dict(path=p, sha256=digest(work/p)) for k, p in IMAGES.items()})
    manifest.write_text(json.dumps(meta, sort_keys=True, indent=2)+"\n")
    return design, graph, args
