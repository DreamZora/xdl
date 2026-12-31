"""Coverage of selected synchronous data pins and mapped simulation models."""
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import tomllib


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(items):
    result = {}
    for k, v in items:
        require(k not in result, f"duplicate key {k}")
        result[k] = v
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)


def invalid(text):
    raise ValueError(f"invalid number {text}")


def table(obj, fields, name):
    require(isinstance(obj, dict) and set(obj) == set(fields.split()), f"invalid fields in {name}")


def names(items):
    return (isinstance(items, list) and all(type(x) is str and x for x in items)
            and len(set(items)) == len(items))


def validate_model(m):
    table(m, "sources files defines", "model")
    require(names(m["sources"]) and m["sources"] and isinstance(m["files"], dict)
            and set(m["sources"]) <= set(m["files"]), "unbound model sources")
    for key, value in m["files"].items():
        require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", key) and isinstance(value, str)
                and re.fullmatch(r"[0-9a-f]{64}", value), f"invalid model file or digest {key}")
    require(names(m["defines"]) and all(re.fullmatch(r"[A-Za-z_]\w*", k) for k in m["defines"]),
            "invalid preprocessor switch")


def contract(raw):
    doc = tomllib.loads(raw.decode())
    table(doc, "format top cells model timing", "contract")
    require(doc["format"] == "xumi-coverage-v1", "unsupported contract version")
    require(isinstance(doc["top"], str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", doc["top"]),
            "unsupported top name")
    counts = doc["cells"]
    require(isinstance(counts, dict) and counts and all(k and type(n) is int and n > 0
            for k, n in counts.items()), "expected positive cell counts")
    m, t = doc["model"], doc["timing"]
    validate_model(m)
    table(t, "settings clock edge frequency_hz port width through capture", "timing")
    require(t["edge"] in ("posedge", "negedge") and isinstance(t["clock"], str) and t["clock"]
            and isinstance(t["port"], str) and t["port"], "invalid event or output")
    require(all(type(t[k]) is int and t[k] > 0 for k in ("frequency_hz", "width")),
            "frequency and width must be positive integers")
    require(isinstance(t["through"], list), "expected output path")
    for step in t["through"]:
        table(step, "type output input", "through")
        require(all(type(x) is str and x for x in step.values()), "invalid path element")
    cap = t["capture"]
    table(cap, "type output clock data parameters", "capture")
    require(names(cap["data"]) and cap["data"] and all(type(cap[k]) is str and cap[k]
            for k in ("type", "output", "clock")), "invalid capture")
    for attrs in (t["settings"], cap["parameters"]):
        require(isinstance(attrs, dict) and all(k and type(v) is str and v for k,v in attrs.items()),
                "invalid settings or parameters")
    require(t["settings"], "missing target identity")
    return doc


def assess(*, contract_path, netlist, routed, report, model_root=None, receipt=None, elaborate=False):
    from .models import models
    from .paths import timing
    files = dict(contract=contract_path, netlist=netlist, routed=routed, report=report)
    data = {k: Path(v).read_bytes() for k, v in files.items()}
    hashes = {k: sha256(raw).hexdigest() for k, raw in data.items()}
    if receipt is not None:
        require(decode(Path(receipt).read_bytes()) == hashes, "receipt does not match artifacts")
    plan = contract(data["contract"])
    top = decode(data["netlist"])["modules"][plan["top"]]
    counts = Counter(cell["type"] for cell in top["cells"].values())
    require(counts == plan["cells"], f"mapped cell inventory mismatch: {dict(counts)}")
    route = decode(data["routed"])["modules"]["top"]
    summary = decode(data["report"])
    checks = timing(plan["timing"], top, route, summary)
    root = Path(contract_path).parent if model_root is None else Path(model_root)
    functional = models(plan, root, data["netlist"], elaborate)
    passed = receipt is not None and checks["status"] == "met" and functional["status"] == "elaborated"
    return dict(format="xumi-coverage-v1", inputs=hashes, binding="checked" if receipt else "unchecked",
                top=plan["top"], cells=dict(counts), timing=checks, model=functional,
                functional_replay="not_run", selected_checks_passed=passed)


def number(x):
    require(type(x) in (float, int) and math.isfinite(x), "expected finite timing value")
    return x
