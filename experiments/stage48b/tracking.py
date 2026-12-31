"""Check source names and compiler-inserted wires at their originating word calls."""

import json
import re

from ..baselines.runner import mapping
from ..rtl_map.audit import require, token
from ..stage7a.runner import check_hierarchy, invoke, success
from ..stage8a.tracking import DIRECT, _locations
from .models import digest


def remove_aliases(defs):
    duplicates = dict.fromkeys(DIRECT, 0)
    for unit in defs.values():
        for fmt in DIRECT:
            wires = unit["netlists"][fmt]["wires"]
            for name in wires.keys() & unit["signals"].keys():
                obj = unit["signals"][name]
                require(name.startswith("xumi$") and wires[name] == dict(
                    line=obj[fmt]["line"], source=obj["source"], msb=obj["msb"], lsb=obj["lsb"]),
                    f"conflicting generated wire {name}")
                del wires[name]
                duplicates[fmt] += 1
    return duplicates


def inspect(work, command, spec, outputs):
    text = success(invoke(work, command, "--emit", "netmap"))
    project = json.loads(text)
    (work / "map.json").write_text(text)
    cmd = [*command, "--verify-map", "map.json"]
    for fmt, output in outputs.items():
        file = "check." + fmt
        (work / file).write_text(output)
        cmd.extend(["--verify-" + fmt, file])
    status = json.loads(success(invoke(work, cmd)))
    require(status == dict(ok=True, top=project["top"], verified=["map", *sorted(outputs)]),
            "incomplete map verification")
    defs = project["definitions"]
    if not any(n.startswith("xumi$") for unit in defs.values() for n in unit["signals"]):
        return mapping(work, command, spec, outputs)
    # The original audit expects each source token to spell the whole signal name.
    # Inserted names live only in the IR and outputs, their source is a call token.
    check_hierarchy(defs, spec.GRAPH)
    for path, checksum in project["sources"].items():
        require(digest((work / path).read_bytes()) == checksum, path)
    duplicates = remove_aliases(defs)
    locations = {fmt: _locations(work, project, outputs[fmt], fmt, False) for fmt in DIRECT}
    lines = {fmt: outputs[fmt].encode().splitlines() for fmt in ("sv", "v")}
    locations.update(sv=0, v=0)
    ir = json.loads(success(invoke(work, command, "--emit", "ir")))["definitions"]
    generated = 0
    for symbol, unit in defs.items():
        code = (work / unit["source"]).read_bytes().splitlines()
        graph = ir[symbol]["signals"]
        require(graph.keys() == unit["signals"].keys(), symbol)
        for name, item in unit["signals"].items():
            node = graph[name]
            require(item["source"] == node["at"] and node["width"] == item["msb"] + 1, name)
            origin = token(code, node["at"]).decode()
            if name.startswith("xumi$"):
                match = re.fullmatch(r"xumi\$(\w+)\$[0-9]+", name)
                require(match and node["role"] == "wire" and "bind" in node, name)
                tag = match.group(1)
                allowed = {"repeat": ("repeat", "sar"), "sign": ("sar",),
                           "distance": ("shl", "shr", "sar")}
                require(origin in allowed.get(tag, ("shl", "shr", "sar")) and
                        (tag in allowed or origin == tag), (name, origin))
                generated += 1
            else:
                require(origin == name.split(".")[0], name)
            for fmt, rows in lines.items():
                word = token(rows, item[fmt]).decode()
                expected = name.replace(".", "$")
                require(word == item[fmt]["name"] and word in (expected, f"\\{expected} "), name)
                locations[fmt] += 1
                for driver in item.get("drivers", {}).values():
                    require(token(rows, driver[fmt]).strip(), name)
                    locations[fmt] += 1
    registers = [signal["width"] for symbol in project["paths"].values()
                 for signal in ir[symbol]["signals"].values() if signal["role"] == "register"]
    return dict(sources=project["sources"], locations=locations, generated=generated, duplicates=duplicates,
                children=len(project["paths"])-1, registers=len(registers), state_bits=sum(registers))
