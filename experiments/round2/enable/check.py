"""Replace one RHS at a time. Both versions pass through the same replay code."""
from collections import Counter
from functools import cache
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from ...baselines import runner
from ...stage5.runner import edit
from ...stage7a.runner import invoke, success
from .cases import FIRST, ROOT, VECTORS, inputs

LIB = Path(__file__).with_name("WordEnable.xum")
# Preserve reset and clear priority at the call site.
# width, state, enable, data expression, explicit RHS, replacement RHS
WORDS = {
    "Fir5": (8, "d1", "valid_in", "data_in",
             "clear ? 0 : valid_in ? data_in : d1", "clear ? 0 : hold.value"),
    "FixedPipe": (8, "limited", "move3", "bounded", "move3 ? bounded : limited", "hold.value"),
    "Counter": (4, "count", "enable", "count +% 1",
                "clear ? 0 : (enable ? count +% 1 : count)", "clear ? 0 : hold.value"),
}


def snippet(top, component):
    width, state, enable, data, rhs, updated = WORDS[top]
    line = f"        next {state} = "
    if not component:
        return line + rhs + "\n"
    param = "W" if top == "Counter" else str(width)
    call = f"        inst hold = WordEnable[W = {param}](en = {enable}, data = {data}, old = {state})\n"
    return call + line + updated + "\n"


def faults(top, component):
    _, state, enable, data, _, _ = WORDS[top]
    name = next(iter(FIRST[top]))
    bad = "(enable | (count == 0))" if top == "Counter" else "1"
    old = f"en = {enable}," if component else f"{enable} ? {data} : {state}"
    new = f"en = {bad}," if component else f"{bad} ? {data} : {state}"
    tests = {name: (top + ".xum", old, new, FIRST[top][name])}
    if top == "Fir5":
        tests["miss_clear"] = ("Fir5.xum", "next d1 = clear ? 0", "next d1 = clear ? d1",
                               FIRST[top]["miss_clear"])
    return tests


def prepare(directory, top, component):
    original, rows = inputs(top)
    filename, *libs = original.SOURCES
    libs = [ROOT / source for source in libs]
    path = directory / f"{top}.xum"
    text = (ROOT / filename).read_text()
    graph = {k: dict(v) for k, v in original.GRAPH.items()}
    if component:
        # Keep the instance declaration above all next statements.
        call, update = snippet(top, True).splitlines(keepends=True)
        text = edit(text, snippet(top, False), update)
        first = text.index("        next ")
        text = text[:first] + call + text[first:]
        unit = f"WordEnable$W${WORDS[top][0]}"
        graph[top]["hold"] = unit
        graph[unit] = {}
        libs.append(LIB)
    path.write_text(text)
    spec = SimpleNamespace(GRAPH=graph, SOURCES=[path, *libs],
                           INPUTS=original.INPUTS, OUTPUTS=original.OUTPUTS,
                           FAULTS=faults(top, component), SEED=getattr(original, "SEED", None),
                           suite=original.suite)
    return spec, runner.interface(spec, rows)


def wrong_width(spec, binary):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command = runner.project(work, binary, spec)
        caller = work / command[1]
        caller.write_text(edit(caller.read_text(), "WordEnable[W = W]", "WordEnable[W = 3]"))
        proc = invoke(work, command, "--emit", "netmap")
        if (proc.returncode != 1 or not re.match(
                r"Counter\.xum:7:\d+: E_TYPE: expected Uint\(3\), got Uint\(4\) for hold.data "
                r"at WordEnable\.xum:2:20 binding Counter.hold to WordEnable\$W\$3 ", proc.stderr)):
            raise ValueError(f"wrong width should identify both call and formal: {proc.stderr}")
        return proc.stderr.strip()


def logic(cells):
    """Flattened one-bit gates. Stop a path at each FF or primary input."""
    drivers = {}
    types = Counter()
    for cell in cells:
        kind = cell["type"]
        types[kind] += 1
        if "DFF" in kind or kind == "$scopeinfo":
            continue
        pins = cell["connections"]
        if not kind.startswith("$_") or len(pins.get("Y", [])) != 1:
            raise ValueError(f"unclassified mapped cell: {kind}")
        output, = pins["Y"]
        if output in drivers:
            raise ValueError(f"multiple drivers: {output}")
        drivers[output] = [bit for pin in pins if pin != "Y" for bit in pins[pin]]

    @cache
    def depth(bit):
        return 0 if bit not in drivers else 1 + max(depth(pin) for pin in drivers[bit])

    return dict(combinational=len(drivers), metadata=types["$scopeinfo"],
                depth=max(map(depth, drivers), default=0), kinds=dict(types))


def hardware(spec, case, binary):
    # Inspect the same mapped netlist that was replayed, before cleanup.
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        command = runner.project(work, binary, spec)
        outputs = {fmt: success(invoke(work, command, "--emit", fmt)) for fmt in runner.FORMATS}
        mapping = runner.mapping(work, command, spec, outputs)
        targets = {}
        for fmt, source in outputs.items():
            info = runner.hardware(work, spec, case, fmt, source, None, mapping["state_bits"])
            mapped = json.loads((work / "mapped.json").read_text())["modules"][case.name]
            info.update(logic(mapped["cells"].values()))
            if info["combinational"] + info["metadata"] + info["flops"] != info["cells"]:
                raise ValueError(f"{case.name} {fmt}: unaccounted cells")
            targets[fmt] = info
    return dict(mapping=mapping, hardware=targets)


def check(top, binaries, quick):
    result = {}
    for component, form in [(False, "explicit"), (True, "component")]:
        with TemporaryDirectory() as tmp:
            spec, case = prepare(Path(tmp), top, component)
            code = snippet(top, component)
            data = runner.execute(spec, case, binaries, quick=True)
            if not quick:
                data.update(hardware(spec, case, binaries["interpreter"]))
            if data["vectors_sha256"] != VECTORS[top]:
                raise ValueError(f"{top}: changed vectors")
            data.update(samples=len(case.vectors), lines=len(code.splitlines()),
                        bytes=len(code.encode()), source=code)
            data["faults"] = {k: runner.execute(spec, case, binaries, quick, k) for k in spec.FAULTS}
            if component and top == "Counter":
                data["wrong_width"] = wrong_width(spec, binaries["interpreter"])
            result[form] = data
    if not quick:
        before, after = result["explicit"], result["component"]
        for key, delta in [("registers", 0), ("state_bits", 0), ("children", 1)]:
            if before["mapping"][key] + delta != after["mapping"][key]:
                raise ValueError(f"{top}: unexpected {key}")
        for target in before["hardware"]:
            if before["hardware"][target]["flops"] != after["hardware"][target]["flops"]:
                raise ValueError(f"{top}: changed {target} mapped flop count")
    return result
