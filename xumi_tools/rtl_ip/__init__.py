"""Bind one checked Xumi model to an explicit Verilog/SystemVerilog implementation."""

import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from ..bind.build import render
from ..ir import SIGNATURE_FORMATS, hierarchy
from ..verify.formal import Interface, run, validate_flat
from .replay import compare


def name(value):
    # Only these names and checked decimal integers enter the Yosys command file.
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError(f"E_NAME: unsupported RTL identifier {value!r}")
    return value


def parameter(value):
    if type(value) is not int or not 0 <= value < (1 << 31):
        raise ValueError(f"E_PARAM: expected a non-negative 31-bit integer, got {value!r}")
    return value


def inspect(work, sources, module, params):
    """Use ports *after* Yosys elaboration; never infer widths by reading HDL text."""
    options = " ".join(f"-chparam {name(k)} {parameter(v)}" for k, v in params.items())
    script = f"""read_verilog -defer -sv {sources}
hierarchy -simcheck -top {name(module)} {options}
proc
flatten
check -assert
write_json interface.json
"""
    try:
        run(["yosys", "-q", "-"], cwd=work, stdin=script)
    except RuntimeError as exc:
        if "defparam" in str(exc):
            raise ValueError(f"E_PARAM: {module} {params}: {exc}") from exc
        raise
    unit = json.loads((work / "interface.json").read_bytes())["modules"][module]
    if "blackbox" in unit["attributes"]:
        raise ValueError(f"E_MODEL: {module} has no executable implementation")
    resolved = {}
    for key, bits in unit.get("parameter_default_values", {}).items():
        if not re.fullmatch("[01]+", bits):
            raise ValueError(f"E_PARAM: {module}.{key} is not a known integer")
        resolved[name(key)] = parameter(int(bits, 2))
    for key, value in params.items():
        if resolved.get(key) != value:
            raise ValueError(f"E_PARAM: {module}.{key} requested {value}, got {resolved.get(key)}")
    ports = {}
    for key, port in unit["ports"].items():
        if port["direction"] not in ("input", "output") or port.get("offset") or port.get("upto"):
            raise ValueError(f"E_PORT: {module}.{key} requires input/output with descending zero-based bits")
        ports[name(key)] = dict(direction=port["direction"], width=len(port["bits"]),
                                signed=bool(port.get("signed")))
    return dict(module=module, parameters=resolved, ports=ports), unit


def model(compiler, source, libs, roots, params, vectors):
    """Ask the same compiler snapshot for mapping, types, hardware and model results."""
    request = dict(version=1, top=source, libs=libs, library_roots=roots, params=params,
                   emit=["ir", "map", "v", "signature"])
    rows = []
    if vectors:
        text = vectors.read_bytes()
        rows = [json.loads(line)["inputs"] for line in text.splitlines()]
        if not rows:
            raise ValueError("E_VECTORS: empty input")
        request.update(sim=str(vectors), stream_trace=True)
    proc = subprocess.run([compiler, "--session-v1"], capture_output=True,
                          input=json.dumps(request).encode() + b"\n", timeout=60)
    if not proc.stdout:
        raise RuntimeError(f"xumi: {proc.stderr.decode(errors='replace')[:500]}")
    reply = json.loads(proc.stdout)
    if not reply["ok"]:
        raise ValueError(json.dumps(reply["diagnostic"], ensure_ascii=False))
    if proc.returncode or proc.stderr:
        raise RuntimeError(f"xumi exited {proc.returncode}: {proc.stderr[:500]}")
    trace = reply.get("trace", [])
    if vectors:
        summary = trace.pop()
        if (len(trace) != len(rows) or summary["status"] != "ok" or summary["engine"] != "interpreter"
                or summary["samples"] != len(rows) or vectors.read_bytes() != text):
            raise ValueError("E_VECTORS: incomplete replay or changed input")
    return reply, rows, trace


def interface(sig):
    domains = sig["domains"]
    if sig["format"] not in SIGNATURE_FORMATS or len(domains) > 1 or sig["latch"]:
        raise ValueError("E_MODEL: expected a combinational or single-clock Xumi interface")
    clock = reset = None
    if domains:
        domain, = domains.values()
        pin = domain["reset"] or {}
        if domain["edge"] != "rising" or pin.get("mode") != "sync" or not pin.get("active_high"):
            raise ValueError("E_MODEL: expected a rising clock and synchronous active-high reset")
        clock, reset = domain["clock"], pin["signal"]
    inputs, outputs = ({name(k): v["width"] for k, v in sig[key].items()}
                       for key in ("inputs", "outputs"))
    if not inputs or not outputs:
        raise ValueError("E_MODEL: IP comparison requires input and output pins")
    return Interface(sig["module"], inputs, outputs, clock, reset)


def bind(artifacts, instance, ip, unit):
    mapping = artifacts["map"]
    key = mapping["paths"][instance]
    _, definitions = hierarchy(artifacts["ir"])
    leaf = definitions[key]
    sites = [p for p, definition in mapping["paths"].items() if definition == key]
    if len(sites) != 1 or leaf.get("instances"):
        raise ValueError(f"E_SCOPE: choose a leaf with a unique specialization; affected: {sites}")
    sig = leaf.get("signature", artifacts["signature"])
    pins = interface(sig)
    if ip["parameters"] != sig["parameters"]:
        raise ValueError(f"E_PARAM: {instance} expected {sig['parameters']}, got {ip['parameters']}")
    entry = dict(cell=ip["module"], logical=instance, cell_parameters=ip["parameters"],
                 ports={}, at=leaf["at"])
    definition = mapping["definitions"][key]
    for direction, widths in (("input", pins.inputs), ("output", pins.outputs)):
        entry[direction+"s"] = widths
        entry[direction+"_pins"] = {k: k for k in widths}
        for pin, width in widths.items():
            item = sig[direction+"s"][pin]
            if item.get("layout") or not re.fullmatch(r"clock|reset|bit|[su]int\[\d+\]", item["type"]):
                raise ValueError(f"E_PORT: {instance}.{pin}: expose a packed scalar port")
            wanted = dict(direction=direction, width=width, signed=item["type"].startswith("sint"))
            got = ip["ports"].get(pin)
            if got != wanted:
                at = item["at"]
                raise ValueError(f"E_PORT: {leaf['source']}:{at['line']}:{at['column']} "
                                 f"{instance}.{pin}: expected {wanted}, got {got}")
            entry["ports"][pin] = definition["signals"][pin]["v"]["name"]
    extra = ip["ports"].keys() - entry["ports"].keys()
    if extra:
        raise ValueError(f"E_PORT: {instance}: extra RTL ports {sorted(extra)}")
    # Apply the existing two-state cell checks to the flattened IP itself.
    validate_flat(pins, {"modules": {"XumiCheck": unit}})
    text = artifacts["v"]
    top = mapping["definitions"][mapping["top"]]["v"]
    if top["name"] == ip["module"] and key == mapping["top"]:
        # A same-named standalone IP keeps its name; its parameter adapter must not.
        adapter = "xumi_bound_" + top["name"]
        text = text.replace(f"module {top['name']}(", f"module {adapter}(", 1)
        top["name"] = adapter
    bound = render(text, mapping, {key: entry}, {}, False)
    ip.update(top=name(top["name"]), instance=instance, source=leaf["source"],
              binding_line=entry["rtl_line"])
    return bound


def check(args, params):
    with TemporaryDirectory(prefix="xumi-ip-") as tmp:
        work = Path(tmp)
        sources = []
        for index, path in enumerate(args.rtl):
            local = f"ip{index}.sv"
            (work / local).write_bytes(path.read_bytes())
            sources.append(local)
        files = " ".join(sources)
        if not args.source:
            ip, _ = inspect(work, files, args.module, params)
            return dict(status="inspected", **ip)

        reply, rows, trace = model(args.compiler, args.source, args.lib, args.library_root,
                                   params, args.sim)
        artifacts = reply["artifacts"]
        mapping = artifacts["map"]
        instance = args.instance or mapping["top"]
        if instance not in mapping["paths"]:
            raise ValueError(f"E_SCOPE: missing instance {instance!r}, available {list(mapping['paths'])}")
        selected = mapping["definitions"][mapping["paths"][instance]]
        ip, unit = inspect(work, files, args.module, selected["parameters"])
        bound = bind(artifacts, instance, ip, unit)
        if reply.get("notices"):
            ip["notices"] = reply["notices"]
        (work / "bound.v").write_text(bound)
        run(["yosys", "-q", "-"], cwd=work, stdin=f"""read_verilog -defer -sv {files}
read_verilog -defer bound.v
hierarchy -simcheck -top {ip['top']}
synth -flatten -top {ip['top']}
check -assert
write_verilog -noattr net.v
""")
        if not args.sim:
            return dict(status="checked", **ip)
        top = interface(artifacts["signature"])
        error = compare(work, top, ip["top"], sources, rows, trace)
        if error:
            return dict(status="mismatch", first=error, **ip)
        if args.out:
            for path, local in zip(args.rtl, sources, strict=True):
                if path.read_bytes() != (work / local).read_bytes():
                    raise ValueError(f"E_MODEL: RTL changed during replay: {path}")
            with args.out.open("x") as stream:
                stream.write(bound)
        return dict(status="sampled", samples=len(rows), **ip)
