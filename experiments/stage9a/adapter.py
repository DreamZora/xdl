"""Narrow adapter. Only this entry point may execute the trusted project Tcl."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from ..project_manifest.__main__ import check_trace, command_for, digest, invoke, snapshot
from ..project_manifest.targets import resolve

CASES = ("pass", "fail", "missing", "typo", "cut")


def identity(path, flag):
    return dict(version=invoke(path.parent, [path], flag).decode().strip(),
                sha256=sha256(path.read_bytes()).hexdigest())


def bind(graph, mapping, primitive):
    """Map this fixture's direct, single-bit port references, never expressions."""
    top = graph["top"]
    design = graph["definitions"][top]
    module, cell, pins = (primitive.config[key] for key in ("module", "cell", "pins"))
    if (top != "demo" or mapping["paths"] != {"demo": top, "demo.a": module, "demo.b": module}
            or not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", cell)
            or pins != {"data": "A", "y": "Y"}):
        raise ValueError(f"{primitive.path}: unsupported fixture binding or pins")
    mapped = mapping["definitions"][top]

    def reference(node):
        value = design["nodes"][node]
        if value["op"] != "ref" or value["width"] != 1:
            raise ValueError(f"{design['source']}:{value['at']}: expected direct one-bit reference")
        return value["signal"]

    # In this fixture, every leaf output has a unique external port alias.
    wires = {"x": "x"}
    for port in ("fast", "slow"):
        alias = reference(design["signals"][port]["drive"])
        wires[alias] = port
    result = ["module demo(input x, output fast, output slow);"]
    rows = {}
    for name, inst in design["instances"].items():
        record = mapped["instances"][name]
        source, sink = reference(inst["inputs"]["data"]), inst["outputs"]["y"]
        if (record["source"] != inst["at"] or record["pins"]["data"]["references"] != [source]
                or record["pins"]["y"]["wire"] != sink or source not in wires or sink not in wires):
            raise ValueError(f"{top}.{name}: inconsistent source or connection in map")
        ports = {pins["data"]: wires[source], pins["y"]: wires[sink]}
        actual = ", ".join(f".{pin}({net})" for pin, net in ports.items())
        result.append(f"  {cell} {name}({actual});")
        rows[f"{top}.{name}"] = dict(cell=cell, pins=ports, package=primitive.name,
                                     version=primitive.version, file=design["source"], **inst["at"])
    result.append("endmodule")
    return dict(netlist="\n".join(result) + "\n", objects=rows)


def parse(log):
    summary = re.fullmatch(r"matched (\d+) fast\.min (\S+) fast\.max (\S+) slow\.min (\S+) slow\.max (\S+)",
                           log.splitlines()[-1] if log else "")
    worst = re.findall(r"^worst slack (\S+)$", log, flags=re.M)
    if not summary or len(worst) != 1 or "Error:" in log:
        raise ValueError(f"incomplete OpenSTA report: {log}")
    count, *values = summary.groups()
    ports = ("fast.min", "fast.max", "slow.min", "slow.max")
    slack = {name: None if v == "none" else float(v) for name, v in zip(ports, values)}
    missing = [name for name, v in slack.items() if v is None]
    status = "incomplete" if missing else "violated" if min(slack.values()) < 0 else "met"
    return dict(matched=int(count), slack_ns=slack, missing=missing, status=status,
                worst_max_ns=float(worst[0]), warnings=log.count("Warning:"),
                sha256=sha256(log.encode()).hexdigest())


def analyze(sta, target, liberty, netlist):
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / "demo.lib").write_bytes(liberty.read_bytes())
        (path / "demo.v").write_text(netlist)
        (path / "demo.tcl").write_bytes(target.toolchain.files["script"].read_bytes())
        cases = {}
        for case in CASES:
            proc = subprocess.run([sta, "-no_init", "-no_splash", "-exit", "demo.tcl"], cwd=path,
                                  env={**os.environ, "CASE": case}, text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  timeout=target.toolchain.config["timeout_s"])
            if proc.returncode:
                raise ValueError(f"OpenSTA {case} failed ({proc.returncode}): {proc.stdout}")
            cases[case] = parse(proc.stdout)
        return cases


def view(target, sta):
    config = target.toolchain.config
    if (config["adapter"] != "opensta-demo-v1" or config["version"] != sta["version"]
            or type(config["timeout_s"]) is not int or config["timeout_s"] <= 0):
        raise ValueError(f"{target.toolchain.name}: unsupported tool {config}, got {sta['version']}")
    family = target.device.requires["family"]
    views = family.requires["views"]
    speed = target.device.config["speed"]
    if (target.primitive.config["cell"] not in family.config["cells"] or speed not in views.files
            or views.config["unit"] != "ns"):
        raise ValueError(f"{target.device.name}: unsupported cell, unit or speed {speed}")
    return views.files[speed]


def build(manifest, compiler, sta, cache):
    """Separate in-process steps. Store an entry only after its producer succeeds."""
    tools = dict(xumi=identity(compiler, "--version"), sta=identity(sta, "-version"))
    keys, elapsed_ns = {}, {}

    def get(step, inputs, produce):
        key = keys[step] = digest([step, inputs])
        if key not in cache:
            start = perf_counter_ns()
            cache[key] = produce()
            elapsed_ns[step] = perf_counter_ns() - start
        return cache[key]

    with TemporaryDirectory() as tmp:
        work, spec = snapshot(manifest, Path(tmp))
        target = resolve(work / manifest.name)
        liberty = view(target, tools["sta"])
        command = command_for(compiler, spec)
        hashes = spec["digests"]

        def emit():
            return [json.loads(invoke(work, command, "--emit", fmt)) for fmt in ("ir", "map")]

        def simulate():
            return {name: check_trace(name, (work / file).read_bytes(),
                                      invoke(work, command, "--sim", file))
                    for name, file in spec["tests"].items()}

        graph, mapping = get("design", [tools["xumi"], hashes["hardware"], hashes["timing"]], emit)
        if graph["top"] != spec["top"]:
            raise ValueError(f"expected top {spec['top']}, got {graph['top']}")
        traces = get("sim", [keys["design"], hashes["tests"]], simulate)
        binding = get("bind", [keys["design"], hashes["primitive"]],
                      lambda: bind(graph, mapping, target.primitive))
        cases = get("sta", [keys["bind"], hashes["device"], hashes["toolchain"], tools["sta"]],
                    lambda: analyze(sta, target, liberty, binding["netlist"]))
        return dict(inputs=spec, tools=tools, keys=keys, ir=digest(graph), map=digest(mapping),
                    traces=traces, binding=binding, cases=cases), elapsed_ns
