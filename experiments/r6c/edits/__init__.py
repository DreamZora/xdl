"""R6c edit contracts. Keep CPU change, firmware change, and arbitration separate."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...interconnect.measure import inventory
from ...r5.edits import fingerprint, sources
from ...stage5.runner import edit
from ...stage7a.runner import invoke, success
from ...stage7d.long_session import encode
from ...stage8b.system import IMAGES
from .. import arbiter, cpu, firmware, system
from ..generate import TOP

ORDER = ("pipe/quiet", "pipe/race", "pipe/quiet", "pipe/retry",
         "old/retry", "old/race", "old/quiet", "pipe/quiet")
SHARED = "SharedRam.xdl"
BINDING = ("d_arid = dma.arid,", "d_arid = dma.araddr,")
FIRST = ("!cpu | prefer_dma", "!cpu | !prefer_dma")
OMIT = ("finish & inject & !injected", "finish & inject & injected")


def workload(name):
    with TemporaryDirectory(prefix="xumi-r6c-source-") as tmp:
        work = Path(tmp)
        case = system.prepare(work, *name.split("/"))
        files = {p.name: p.read_text() for p in work.iterdir() if p.is_file()}
    body, scan = case.rows[:case.samples], case.rows[case.samples:]
    if len(scan) != 256 or any(p["scan_addr"] != i or not p["scan"] or not p["rst"]
                               for i, (p, _, _) in enumerate(scan)):
        raise ValueError("incomplete memory scan")

    def scanned(signal):
        return b"".join(post[signal].to_bytes(4, "little") for _, post, _ in scan)

    if scanned("probe_rom") != firmware.image(case.profile):
        raise ValueError("different firmware on readback")
    state = cpu.audit(body, case.profile)
    memory = arbiter.audit(body, case.profile, scanned("probe_ram"))
    evidence = dict(samples=case.samples, retired=state["retired"], interrupts=state["irq_count"],
                    collisions=memory["collisions"], writes=len(memory["writes"]),
                    writes_sha256=fingerprint(encode(memory["writes"])),
                    ram_sha256=memory["memory_sha256"], vectors_sha256=fingerprint(files["vectors.jsonl"]),
                    manifest_sha256=fingerprint(files["project.json"]))
    return case, files, evidence


def mutate(files, fault):
    if fault == "image":
        # Preserve the DATA filename but make the first word unparseable.
        return files | {"data.hex": "?"+files["data.hex"][8:]}
    file = TOP+".xdl" if fault == "width" else SHARED
    before, after = {"width": BINDING, "priority": FIRST, "retry": OMIT}[fault]
    return files | {file: edit(files[file], before, after)}


def expected(files, before, graph):
    # Images are dependencies of their memory definitions, not the whole project.
    if not before:
        return set(graph)
    changed = {key for key in files.keys() | before.keys() if files.get(key) != before.get(key)}
    leaves = {module for module in graph if module.split("$")[0]+".xdl" in changed}
    for path, owner in (("code.hex", "BootRom"), ("data.hex", "SharedRam")):
        if path in changed:
            leaves.add(owner)
    while True:
        parents = {unit for unit, children in graph.items() if leaves.intersection(children.values())}
        if parents <= leaves:
            return leaves
        leaves |= parents


def shape(work, cmd, case, outputs):
    # Add exactly one explicitly separate L0 timing constraint for this probe.
    (work/"test.xdlt").write_text(f"timing for {TOP} {{ clock clk = 10ns }}\n")
    timing = json.loads(success(invoke(work, cmd, "--timing", "test.xdlt", "--emit", "timing")))
    ir, mapping = outputs["ir"], outputs["map"]
    units = ir["definitions"]
    comb = {m for m, d in units.items() if not d["domains"]}
    children = sum(len(edges) for edges in case.graph.values())
    counts = inventory(ir, mapping, timing, TOP, case.graph, children, comb)
    memories = {}
    for path, name in mapping["paths"].items():
        for mem in units[name].get("memories", {}).values():
            symbol = mem["image"]
            wanted = firmware.image(case.profile) if symbol == "CODE" else firmware.data()
            if (symbol in memories or mem["initial_sha256"] != sha256(wanted).hexdigest()
                    or (mem["width"], mem["depth"]) != (32, 256)):
                raise ValueError(f"invalid image or shape at {path}")
            memories[symbol] = path
            counts["memory_bits"] += mem["width"] * mem["depth"]
    if memories != {"CODE": "DmaSoc.boot", "DATA": "DmaSoc.shared"}:
        raise ValueError("unexpected image ownership")
    return counts


def artifacts(outputs, files):
    result = {k: fingerprint(v if isinstance(v, str) else encode(v)) for k, v in outputs.items()}
    mapping = outputs["map"]
    if (set(outputs) != {"v", "sv", "ir", "map"}
            or mapping["sources"] != {p: fingerprint(s) for p, s in sources(files).items()}
            or mapping["images"] != {k: fingerprint(files[p]) for k, p in IMAGES.items()}
            or any(result[k] != mapping["outputs"][k]["sha256"] for k in ("v", "sv"))):
        raise ValueError("different source, image or output than mapped")
    return result
