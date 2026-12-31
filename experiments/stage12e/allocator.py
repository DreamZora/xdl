"""Use the published trajectory and the same physical-port and fault checks."""
from hashlib import sha256
import json

from xumi_tools.topology import origin

from ..round2.known.observe import references
from ..round3.allocator import Case, FAULTS, ROOT, SOURCE
from ..round3.allocator.__main__ import check_events, refuse
from ..round3.allocator.hardware import verify
from ..round3.allocator.oracle import rows
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage7d.measure import digest
from ..stage8a.tracking import FORMATS
from ..stage8b.simulation.trace import stimuli
from .generate import allocator


def storage(work, binary, path):
    mapping = json.loads(success(invoke(work, [binary, path.name], "--emit", "netmap")))
    if mapping["sources"] != {path.name: digest(path)}:
        raise ValueError("stale storage map")
    contents = mapping["definitions"]["Allocator"]["memories"]
    if set(contents) != {"notes_a", "notes_b"}:
        raise ValueError("wrong storage inventory")
    positions = {}
    for row, (name, depth) in enumerate((("a", 4), ("b", 3))):
        item = contents["notes_" + name]
        read, write = item["read"], item["write"]
        if ((item["width"], item["depth"], read["mode"], read["latency"]) != (4, depth, "read_old", 1)
                or len(item["gates"]["words"]) != depth
                or read["address"]["references"] != ["r" + name]
                or read["enable"]["references"] != ["drop_" + name]
                or write["address"]["references"] != ["slot_" + name]
                or write["data"]["references"] != ["tag_" + name]
                or write["mask"]["references"] != ["mask_" + name]
                or write["enable"]["references"] != ["get_" + name]):
            raise ValueError(f"notes_{name}: wrong depth, read policy or port source")
        for role, node in (("tags", item), ("read", read), ("write", write)):
            point = origin(path, node["source"]["line"])
            if (point["role"], point["coordinate"]) != (role, [row]):
                raise ValueError(f"notes_{name}: wrong {role} attribution")
        positions[name] = dict(xumi=item["source"], **{target: item[target] for target in FORMATS})
    return positions, mapping["outputs"]


def allocation(work, binary, quick):
    work.mkdir()
    path = work / SOURCE.name
    allocator().write(path)
    if path.read_bytes() != SOURCE.read_bytes():
        raise ValueError("generated Allocator differs from the hand-written project")
    source = path.read_text()
    vector = list(rows())
    fingerprint = sha256(json.dumps(vector, sort_keys=True).encode()).hexdigest()
    if fingerprint != json.loads((ROOT / "first.json").read_text())["rows_sha256"]:
        raise ValueError("trajectory changed")
    (work / "events.jsonl").write_text(stimuli(vector))
    ref = references(vector, Case.ports[1])
    positions, outputs = storage(work, binary, path)
    results = {}
    for key in ("base", *FAULTS):
        text, expected = source, None
        item = {}
        if key != "base":
            old, new, expected = FAULTS[key]
            text = edit(source, old, new)
            item["original_location"] = origin(path, source[:source.index(old)].count("\n") + 1)
        path.write_text(text)
        events = check_events(work, binary, ref, expected, key)
        item["events"] = {kind: result["first"] for kind, result in events.items()}
        if not quick:
            item["hardware"] = {}
            for target in FORMATS:
                code = success(invoke(work, [binary, path.name], "--emit", target))
                if key == "base" and sha256(code.encode()).hexdigest() != outputs[target]["sha256"]:
                    raise ValueError(f"stale {target} mapping")
                stats = verify(work, target, code, vector, expected)
                if stats["mapped_flops"] != 47:
                    raise ValueError(f"{key}/{target}: wrong number of register bits")
                item["hardware"][target] = stats
        results[key] = item
        path.write_text(source)
    duplicate = refuse(work, binary, source)
    return dict(source=digest(SOURCE), samples=len(vector), rows_sha256=fingerprint,
                cases=results, duplicate=duplicate, storage=positions)
