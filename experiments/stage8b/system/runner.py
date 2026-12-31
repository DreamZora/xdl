"""Check clock and image bindings before replaying the complete native system."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...axi_lite.replay import simulation
from ...interconnect.measure import inventory
from ...mcu.measure import COMBINATIONAL
from ...mcu.replay import files
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest
from . import audit, IMAGES, mcu, prepare


def structure(work, command, case):
    (work / "clock.xdlt").write_text("timing for NativeMcu { clock clk = 10ns }\n")
    ir, mapping, timing = [json.loads(success(invoke(work, command, "--timing", "clock.xdlt",
                                                   "--emit", kind, timeout=45)))
                           for kind in ("ir", "map", "timing")]
    expected = {key: digest(work / path) for key, path in IMAGES.items()}
    if mapping["sources"] != files(work) or mapping["images"] != expected:
        raise ValueError("stale Xumi or image input")
    children = case.record["children"] + 3  # board plus both targets
    counts = inventory(ir, mapping, timing, case.ports.name, case.graph, children, COMBINATIONAL)
    memory_bits = 0
    for document in (ir, mapping):
        units = {k: v["memories"] for k, v in document["definitions"].items() if v.get("memories")}
        if units.keys() != {"BootRom", "ScratchRam"}:
            raise ValueError("unexpected storage inventory")
        for unit, name, image in (("BootRom", "CODE", case.reference.rom),
                                  ("ScratchRam", "DATA", case.reference.ram)):
            (label, entry), = units[unit].items()
            write = entry["write"]
            if (label != "cells" or entry["image"] != name or entry["read"]["mode"] != "read_now"
                    or entry["initial_sha256"] != sha256(image).hexdigest()
                    or (entry["width"], entry["depth"], entry["address_width"]) != (32, 256, 8)
                    or (write is not None) != (unit == "ScratchRam")
                    or (write is not None and write["mask"] is None)):
                raise ValueError(f"{unit}: invalid memory shape or bytes")
            if document is ir:
                memory_bits += entry["width"] * entry["depth"]
    return dict(children=children, clock_bindings=counts["clock_bindings"], sta=counts["sta"],
                memory_bits=memory_bits, images=expected,
                storage_sources={name: h for name, h in mapping["sources"].items()
                                 if name not in case.record["sources"]})


def verify(compiler, stage, profile, *, rebuild=False, orc=None):
    with TemporaryDirectory(prefix="xumi-native-") as folder:
        work = Path(folder)
        case = prepare(work, stage, profile, rebuild=rebuild)
        command = [compiler, *case.args]
        project = structure(work, command, case)
        observed = simulation(work, command, "interpreter", case.rows)
        result = audit.check(case, observed)
        ref = case.reference
        events = ref.events
        project.update(manifest_sha256=case.record["manifest_sha256"],
                       firmware_sha256=case.record["firmware"]["image_sha256"],
                       resets=ref.resets, fetches=sum(e.op == "F" for e in events),
                       errors=sum(e.port == "m1" for e in events),
                       reads=sum(e.port == "s1" and e.op == "R" for e in events),
                       writes=sum(e.port == "s1" and e.op == "W" for e in events),
                       observations_sha256=sha256(json.dumps(result, sort_keys=True).encode()).hexdigest(),
                       engine="interpreter")
        if orc:
            proc = invoke(work, [orc, *case.args], "--sim", "vectors.jsonl", "--engine", "orc")
            marker = "E_TARGET: LLVM ORC does not support memory cells"
            if proc.returncode != 1 or proc.stdout or marker not in proc.stderr:
                raise ValueError(f"unexpected ORC result {proc.stderr[:300]}")
            project["orc_rejection"] = proc.stderr.strip()
        inputs = dict(samples=case.samples, scan=mcu.SIZE//4,
                      vectors_sha256=digest(work / "vectors.jsonl"),
                      final_sha256=sha256(ref.final).hexdigest())
        return inputs, project
