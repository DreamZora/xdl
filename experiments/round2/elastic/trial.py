"""Compare explicit state, public Elastic, and a counterexample-driven placement test."""
from collections import Counter
from difflib import SequenceMatcher
from functools import cache
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...baselines.runner import (FORMATS, execute, hardware, interface, invoke, mapping,
                                 project, success)
from ...stage5.runner import edit
from ...stage7d.edits import finish, launch
from ...stage7d.measure import digest
from .cases import ELASTIC, experiment


def boundary(work, spec, top):
    """Move the zero mask to the caller only. Stored exposes stale data when empty."""
    raw = edit(ELASTIC.read_text(), "module Elastic[", "module Stored[")
    raw = edit(raw, "full ? payload : 0", "payload")
    lib = work / "Stored.xum"
    lib.write_text(raw)
    text = spec.SOURCES[0].read_text().replace(" = Elastic[", " = Stored[")
    for pin in ("data_out", "seq_out", "y"):
        prefix = f"drive {pin} = "
        if prefix in text:
            value = text.split(prefix, 1)[1].splitlines()[0]
            text = edit(text, prefix + value, prefix + "s2.valid_out ? " + value + " : 0")
    caller = work / (top + ".xum")
    caller.write_text(text)
    spec.SOURCES[0], spec.SOURCES[-1] = caller, lib
    spec.GRAPH = {name.replace("Elastic", "Stored"):
                  {k: v.replace("Elastic", "Stored") for k, v in links.items()}
                  for name, links in spec.GRAPH.items()}
    # A deliberately missing mask must expose the same stale words as the
    # public Elastic with its internal zero mask removed.
    pin = "data_out" if top == "Chain" else "seq_out"
    expr = text.split(f"drive {pin} = ", 1)[1].splitlines()[0]
    spec.FAULTS = {"unmasked": (caller.name, expr, expr.split(" ? ")[1].split(" : ")[0],
                                spec.FAULTS["stale"][-1])}


def metrics(module):
    """Count logic cells only, and follow the flattened reverse path up to state."""
    ports = module["ports"]
    source, = ports["ready_out"]["bits"]
    sink, = ports["ready_in"]["bits"]
    drivers = {}
    kinds = Counter()
    for cell in module["cells"].values():
        kind = cell["type"]
        kinds[kind] += 1
        if "DFF" in kind or kind == "$scopeinfo":
            continue
        pins = cell["connections"]
        if not kind.startswith("$_") or len(pins.get("Y", [])) != 1:
            raise ValueError(f"unexpected mapped cell {kind}")
        bit = pins["Y"][0]
        if bit in drivers:
            raise ValueError(f"duplicate driver {bit}")
        drivers[bit] = (kind, [b for k, values in pins.items() if k != "Y" for b in values])

    @cache
    def depths(bit):
        if bit not in drivers:
            return (0, 0 if bit == source else None)
        _, inputs = drivers[bit]
        paths = [depths(b) for b in inputs]
        reverse = [r for _, r in paths if r is not None]
        return 1 + max(d for d, _ in paths), 1 + max(reverse) if reverse else None

    total, ready = depths(sink)
    if ready is None or source == sink:
        raise ValueError("no combinational backpressure from ready_out to ready_in")
    return dict(combinational=len(drivers), metadata=kinds["$scopeinfo"],
                muxes=kinds["$_MUX_"], ready_depth=ready, ready_cone=total,
                logic_depth=max(depths(bit)[0] for bit in drivers))


def edits(work, command, graph):
    """A changed library invalidates every specialization, but not Mul8."""
    request = dict(version=1, top=command[1], libs=command[3::2], emit=["sv", "v"])
    message = (json.dumps(request) + "\n").encode()
    session = [command[0], "--session-v1"]
    process = launch(work, session)
    path = work / request["libs"][-1]
    old = path.read_text()
    new = edit(old, "!full | ready_out", "ready_out | !full")
    rebuilt = []
    try:
        for sequence, text in enumerate((old, old, new, old)):
            path.write_text(text)
            process.stdin.write(message)
            process.stdin.flush()
            reply = json.loads(process.stdout.readline())
            required = [set(graph), set(), set(graph)-{"Mul8"}, set(graph)-{"Mul8"}][sequence]
            if (not reply["ok"] or set(reply["rebuilt"]) != required or
                    set(reply["reused"]) != set(graph)-required):
                raise ValueError(f"wrong incremental scope {reply.get('rebuilt')}")
            for target in request["emit"]:
                if reply["artifacts"][target] != success(invoke(work, command, "--emit", target)):
                    raise ValueError(f"stale {target} after editing {path.name}")
            rebuilt.append(sorted(required))
        finish(process, 0)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    return rebuilt


def footprint(work, spec, top, reference):
    names = [p.name for p in spec.SOURCES]
    files = {n: (work / n).read_bytes() for n in names}
    caller = files[names[0]].splitlines()
    same = sum(block.size for block in SequenceMatcher(None, reference, caller,
                                                       autojunk=False).get_matching_blocks())
    lines = {p: len(text.splitlines()) for p, text in files.items()}
    return dict(lines=lines, caller_added=len(caller)-same, caller_removed=len(reference)-same,
                caller_bytes=len(files[names[0]]), total_lines=sum(lines.values()),
                expanded_lines=len(caller) + sum(lines["Mul8.xdl"] if dep == "Mul8" else lines[names[-1]]
                                                  for dep in spec.GRAPH[top].values()),
                sha256={n: digest(work / n) for n in names})


def calls(work, command, top):
    netmap = json.loads(success(invoke(work, command, "--emit", "netmap")))
    definitions = netmap["definitions"]
    instances = definitions[top]["instances"]
    sites = {}
    for label in ("s0", "s1", "s2"):
        path = f"{top}.{label}"
        definition = netmap["paths"][path]
        site = instances[label]
        body = definitions[definition]
        payload = body["signals"]["payload"]["drivers"]["next"]["source"]
        sites[path] = dict(call_line=site["source"]["line"], definition=definition,
                           implementation=body["source"], write_line=payload["line"])
    return sites


def run_trial(top, mode, binaries, quick):
    if mode not in ("explicit", "library", "boundary"):
        raise ValueError(mode)
    with TemporaryDirectory(prefix="xumi-elastic-") as tmp:
        work = Path(tmp)
        spec, rows, coverage = experiment(work, top, mode != "explicit")
        if mode == "boundary":
            boundary(work, spec, top)
        case = interface(spec, rows)
        result = execute(spec, case, binaries, True)
        result.update(coverage=coverage, samples=len(rows), faults={})
        command = project(work, binaries["interpreter"], spec)
        explicit = experiment(work, top, False)[0].SOURCES[0].read_bytes().splitlines()
        result["source"] = footprint(work, spec, top, explicit)
        if not quick:
            formats = {t: success(invoke(work, command, "--emit", t)) for t in FORMATS}
            locations = mapping(work, command, spec, formats)
            bits = 27 if top == "Chain" else 86
            if locations["state_bits"] != bits:
                raise ValueError(f"{top}: state size changed")
            result.update(mapping=locations, hardware={})
            for target, text in formats.items():
                stats = hardware(work, spec, case, target, text, None, bits)
                mapped = json.loads((work / "mapped.json").read_text())["modules"][top]
                stats.update(metrics(mapped))
                if (stats["flops"] != bits or
                        stats["cells"] != bits + stats["metadata"] + stats["combinational"]):
                    raise ValueError(f"{top}: unexpected mapped state")
                result["hardware"][target] = stats
            if mode != "explicit":
                result["sites"] = calls(work, command, top)
                result["rebuilt"] = edits(work, command, spec.GRAPH)
        for fault in spec.FAULTS:
            result["faults"][fault] = execute(spec, case, binaries, quick, fault)
        return result
