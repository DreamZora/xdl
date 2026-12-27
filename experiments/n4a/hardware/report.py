"""Tie a replay record to the four exports and the concrete source graph."""
from collections import Counter
import json
from pathlib import Path
import subprocess

from ...stage7d.measure import digest
from . import TARGETS
from .structure import instances


def versions(compiler):
    result = {"compiler_sha256": digest(compiler)}
    for tool in ("yosys", "iverilog", "vvp"):
        version = subprocess.run([tool, "-V"], capture_output=True, text=True, check=True, timeout=30)
        result[tool] = (version.stdout or version.stderr).splitlines()[0]
    return result


def provenance(project: Path, compiler, args, expected=None):
    manifest = json.loads((project/"project.json").read_bytes())
    images = {k: v["sha256"] if isinstance(v, dict) else v for k, v in manifest["images"].items()}
    file = project/"netmap.json"
    with file.open("wb") as output:
        subprocess.run([compiler, *args, "--emit", "netmap"], cwd=project, env={"PATH": ""},
                       stdout=output, check=True, timeout=300)
    netmap = json.loads(file.read_bytes())
    top = manifest["top"]
    if (netmap["format"] != "xdl-netmap-v1" or netmap["top"] != top or netmap["images"] != images
            or netmap["sources"] != manifest["sources"] or netmap["outputs"].keys() != set(TARGETS)):
        raise ValueError("netmap does not match the selected project")
    graph = {name: {k: inst["definition"] for k, inst in unit["instances"].items()}
             for name, unit in netmap["definitions"].items()}
    paths = instances(graph, top)
    if paths != netmap["paths"] or (expected is not None and graph != expected):
        raise ValueError("unexpected specialization or instance path")
    return graph, dict(top=top, project_sha256=digest(project/"project.json"),
                       netmap_sha256=digest(file), images=images, paths=paths, outputs=netmap["outputs"])


def validate(record, targets=TARGETS):
    """Offline integrity checks. These do not replace a simulator run."""
    source, trace, results = (record[k] for k in ("source", "trace", "results"))
    n = trace["samples"]
    if (trace["scan"] != 1024 or n != trace["execution"]+1024 or trace["phases"] != n*2-1
            or trace["observed_bits"] != sum(trace["signals"].values()) or trace["omitted"]):
        raise ValueError("incorrect execution, scan or phase coverage")
    paths = source["paths"]
    copies = Counter(paths.values())
    if copies["Pe"] != 16 or copies["TileQueue"] != 1 or results.keys() != set(targets):
        raise ValueError("unexpected array or output selection")
    for name, result in results.items():
        raw, mapped = result["raw"], result["mapped"]
        if (result["export"]["sha256"] != source["outputs"][name]["sha256"]
                or raw["definitions"] != len(copies) or raw["instances"] != len(paths)
                or {k: v["copies"] for k, v in raw["units"].items()} != copies):
            raise ValueError(f"{name}: wrong export or physical hierarchy")
        if (raw["flops"] != sum(v["flops"]*v["copies"] for v in raw["units"].values())
                or raw["primitives"] != sum(v["cells"]*v["copies"] for v in raw["units"].values())
                or mapped["cells"] != mapped["flops"]+mapped["combinational"]
                or mapped["depth"] != sum(mapped["path"]["gates"].values())):
            raise ValueError(f"{name}: inconsistent resource attribution")
        if result["replayed"] != dict(raw=n, mapped=n):
            raise ValueError(f"{name}: incomplete replay")
        required = {"mapped": mapped["cells"]}
        if name == "gates":
            required["raw"] = raw["primitives"]
        if result["roundtrip"].keys() != required.keys():
            raise ValueError(f"{name}: missing round trip")
        for stage, count in required.items():
            checked = result["roundtrip"][stage]
            if (checked["primitives"] != count or not 0 < checked["groups"] <= count
                    or checked["initialized_bits"] != 32768):
                raise ValueError(f"{name} {stage}: inconsistent restored graph")
