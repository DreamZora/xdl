"""Inspect generated IRQ hierarchy, check identities and replay an incremental size walk."""
from hashlib import sha256
import json
from types import SimpleNamespace

from xumi_tools.topology import origin

from ..baselines.runner import execute, interface
from ..conv.edits.session import session
from ..interconnect.edits import clean, message, normalized, vectors
from ..irq_scale import model
from ..stage5.runner import edit
from ..stage7a.runner import invoke, success
from ..stage7d.check_session import request
from ..stage7d.measure import digest
from ..stage8a.tracking import FORMATS
from .generate import interrupt_project


def check_coordinates(folder, mapping, groups):
    """Join the actual compiler's instance locations to the generated source."""
    if len(mapping["paths"]) != 1 + groups * 33:
        raise ValueError("incomplete IRQ hierarchy")
    for unit, role, count in (("IrqTree", "group", groups), ("IrqBank", "line", 32)):
        path = folder / (unit + ".xum")
        if (mapping["definitions"][unit]["source"] != path.name
                or mapping["sources"][path.name] != digest(path)):
            raise ValueError(f"stale Xumi map for {unit}")
        for i in range(count):
            item = mapping["definitions"][unit]["instances"][role + str(i)]
            point = origin(path, item["source"]["line"])
            if (point["role"], point["coordinate"]) != (role, [i]):
                raise ValueError(f"{unit}.{role}{i} has wrong origin {point}")
    for i in range(groups):
        for j in range(32):
            if mapping["paths"][f"IrqTree.group{i}.line{j}"] != "IrqCell":
                raise ValueError(f"wrong cell at {i},{j}")


def swap(path, first, second, fault):
    text = path.read_text()
    start, stop = text.index(first), text.index(second) + len(second)
    old = text[start:stop]
    new = edit(edit(edit(old, first, "TEMP"), second, first), "TEMP", second)
    return path.name, old, new, fault


def irq(work, binary, groups, quick):
    work.mkdir()
    interrupt_project(work, groups)
    top, graph, _ = model.design(groups)
    rows, events = model.suite(groups, quick=False)
    sources = tuple(work / f"{name}.xum" for name in graph)
    cmd = [binary, "IrqTree.xum", "--lib", "IrqBank.xum", "--lib", "IrqCell.xum"]
    mapping = json.loads(success(invoke(work, cmd, "--emit", "netmap")))
    check_coordinates(work, mapping, groups)
    faults = {}
    if groups == 3:
        faults["swap_lanes"] = swap(sources[1], "pulse = bit_at(events, 27)", "pulse = bit_at(events, 28)",
                                    (10, "after", "pending", 0xaaaaaaaa, 0xb2aaaaaa))
        faults["swap_groups"] = swap(sources[0], "events = events1,", "events = events2,",
                                     (2, "after", "pending", 0x80000000, 0))
    spec = SimpleNamespace(SOURCES=sources, GRAPH=graph, FAULTS=faults, OUTPUTS=top.outputs,
                           INPUTS={k: v for k, v in top.inputs.items() if k != "clk"})
    case = interface(spec, rows)
    binaries = {"interpreter": binary}
    base = execute(spec, case, binaries, quick)
    if not quick:
        if any(base["hardware"][t]["sha256"] != mapping["outputs"][t]["sha256"] for t in FORMATS):
            raise ValueError("stale output locations")
        if (base["mapping"]["state_bits"] != 64 * groups
                or any(t["flops"] != 64 * groups for t in base["hardware"].values())):
            raise ValueError("missing state or extra registers")
    failures = {}
    for key in faults:
        fault = execute(spec, case, binaries, quick, key)
        location = origin(work / fault["source"], fault["line"])
        fault["original_location"] = location
        unit = "IrqBank" if key == "swap_lanes" else "IrqTree"
        instance = "line27" if key == "swap_lanes" else "group1"
        pin = "pulse" if key == "swap_lanes" else "events"
        endpoint = mapping["definitions"][unit]["instances"][instance]["pins"][pin]
        if endpoint["actual"]["line"] != fault["line"]:
            raise ValueError(f"{unit}.{instance}.{pin}: wrong original line")
        fault["original_pin"] = {t: endpoint[t] for t in (*FORMATS, "actual")}
        failures[key] = fault
    return dict(samples=len(rows), events=events, normal=base, faults=failures)


def walk(work, binary):
    work.mkdir()
    history, seen = [], {}
    with session(work, binary) as warm:
        for groups in (30, 31, 32, 31, 30):
            interrupt_project(work, groups)
            rows, _ = model.suite(groups, quick=False)
            (work / "read.jsonl").write_text(vectors(rows))
            files = {path.name: path.read_text() for path in work.glob("*.xum")}
            files["read.jsonl"] = (work / "read.jsonl").read_text()
            req = message("IrqTree.xum", files, ["map", "sv", "v", "rtlil", "gates"])
            reply = request(warm, req)
            definitions = {"IrqTree", "IrqBank", "IrqCell"}
            rebuilt = {"IrqTree"} if history else definitions
            if (not reply["ok"] or set(reply["rebuilt"]) != rebuilt
                    or set(reply["reused"]) != definitions - rebuilt
                    or reply["trace"][-1]["checked"] != len(rows)):
                raise ValueError(f"unexpected rebuild or trace at {groups}: {reply.get('diagnostic')}")
            fresh, _ = clean(binary, files, req)
            fingerprint = sha256(fresh.encode()).hexdigest()
            if normalized(reply) != fresh or seen.setdefault(groups, fingerprint) != fingerprint:
                raise ValueError(f"{groups}: stale artifacts or trace")
            check_coordinates(work, reply["artifacts"]["map"], groups)
            history.append(dict(groups=groups, samples=len(rows), rebuilt=sorted(rebuilt),
                                response_sha256=fingerprint))
    return history
