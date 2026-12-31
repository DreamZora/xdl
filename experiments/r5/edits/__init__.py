"""Predict the scope of each R5 edit from its sources and instance graph."""
from difflib import SequenceMatcher
from hashlib import sha256

from ...stage7a.runner import check_hierarchy
from ...stage7d.long_session import encode
from ...stage8b.system import IMAGES

OWNERS = {"CODE": "BootRom", "DATA": "ScratchRam"}


def fingerprint(text):
    return sha256(text.encode()).hexdigest()


def sources(files):
    return {p: text for p, text in files.items() if p.endswith(".xdl")}


def rebuild(previous, files, graph):
    """An edited definition invalidates each of its parents, through to the root."""
    changed = {p for p in files if files[p] != previous.get(p)}
    affected = {name for name in graph if name.split("$")[0] + ".xdl" in changed}
    affected.update(OWNERS[symbol] for symbol, name in IMAGES.items() if name in changed)
    while True:
        parents = {name for name, children in graph.items() if affected.intersection(children.values())}
        if parents <= affected:
            return affected
        affected |= parents


def diff(before, after):
    """File and line counts in the materialized Xumi project, excluding test inputs."""
    left, right = sources(before), sources(after)
    changes = {}
    for path in sorted(left.keys() | right.keys()):
        a, b = (tree.get(path, "").splitlines() for tree in (left, right))
        if a == b:
            continue
        common = sum(s.size for s in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
        changes[path] = dict(deleted=len(a)-common, inserted=len(b)-common)
    return dict(removed=sorted(left.keys()-right.keys()), added=sorted(right.keys()-left.keys()),
                modified=sorted(changes.keys() & left.keys() & right.keys()),
                unchanged=len(left.keys()-changes.keys()), changes=changes,
                deleted=sum(d["deleted"] for d in changes.values()),
                inserted=sum(d["inserted"] for d in changes.values()))


def hierarchy(graph, name="NativeMcu", path="NativeMcu"):
    yield path, name
    for child, definition in graph[name].items():
        yield from hierarchy(graph, definition, f"{path}.{child}")


def structure(files, graph, artifacts):
    """Validate each path and file independently of the compiler's map verifier."""
    ir, mapping = artifacts["ir"], artifacts["map"]
    modules = ir["definitions"]
    check_hierarchy(modules, graph)
    paths = dict(hierarchy(graph))
    xumi = sources(files)
    if (mapping["paths"] != paths or set(mapping["definitions"]) != set(graph)
            or mapping["sources"] != {p: fingerprint(s) for p, s in xumi.items()}
            or mapping["images"] != {k: fingerprint(files[p]) for k, p in IMAGES.items()}):
        raise ValueError("incorrect instance, definition, input or image map")
    for target in ("v", "sv"):
        if mapping["outputs"][target]["sha256"] != fingerprint(artifacts[target]):
            raise ValueError(f"incorrect {target} digest")
    instances = [modules[name] for name in paths.values()]
    bindings = [inst for d in instances for inst in d.get("instances", {}).values()]
    return dict(files=len(xumi), lines=sum(len(s.splitlines()) for s in xumi.values()),
                sources_sha256=fingerprint(encode(mapping["sources"])),
                definitions=len(graph), instances=len(paths)-1,
                input_bindings=sum(len(b["inputs"]) for b in bindings),
                control_bindings=sum(len(b["controls"]) for b in bindings),
                board_ports=sum(len(modules["Mcu"]["signature"][k]) for k in ("inputs", "outputs")),
                ir_nodes=sum(len(d["nodes"]) for d in instances))
