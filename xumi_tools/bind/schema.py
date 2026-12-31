"""Data-only binding schema. Resolving a package never executes a model."""
from collections import Counter
import re

NAME = r"[A-Za-z_][A-Za-z0-9_]*"
KEY = rf"{NAME}(?:\.{NAME})*"
MAX_WIDTH = 65536


def require(ok, message, code="E_BIND"):
    if not ok:
        raise ValueError(f"{code}: {message}")


def match(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def fields(obj, required, optional=""):
    require(isinstance(obj, dict), "expected table")
    missing = set(required.split()) - obj.keys()
    extra = obj.keys() - set((required+" "+optional).split())
    require(not missing and not extra, f"missing {sorted(missing)}, unexpected {sorted(extra)}")


def names(obj, role):
    require(isinstance(obj, dict) and all(match(NAME, k) for k in obj), f"invalid {role} names")


def literal(value):
    """Restrict parameters to explicit literals, never accept HDL fragments."""
    if type(value) is int:
        return value >= 0
    if match(r'"[A-Za-z0-9_.-]+"', value):
        return True
    if not isinstance(value, str):
        return False
    m = re.fullmatch(r"([1-9][0-9]{0,4})'([bdh])([0-9a-fA-F]+)", value)
    if not m:
        return False
    width, base, digits = m.groups()
    try:
        return int(digits, {"b": 2, "d": 10, "h": 16}[base]).bit_length() <= int(width) <= MAX_WIDTH
    except ValueError:
        return False


def pin_connections(binding, rtl_names=None):
    """Render named connections and ensure each declared bit is covered."""
    result = {}
    for direction in ("input", "output"):
        widths = binding[direction+"s"]
        pins = binding[direction+"_pins"]
        input_pin = direction == "input"
        used = Counter()

        def atom(text, bit):
            if input_pin and text in ("0", "1"):
                return "1'b"+text, 1
            m = re.fullmatch(rf"(!?)({NAME})(?:\[([0-9]{{1,5}})\])?", text)
            require(m and m[2] in widths and (input_pin or not m[1]), f"{key}: invalid {text!r}", "E_PIN")
            negate, port, index = m.groups()
            width = widths[port]
            target = rtl_names[port] if rtl_names is not None else port
            if index is None:
                require(not bit or width == 1, f"{key}: missing bit index on {port}", "E_PIN")
                used.update((port, i) for i in range(width))
            else:
                i = int(index)
                require(i < width, f"{key}: {port}[{i}] exceeds width {width}", "E_PIN")
                used[port, i] += 1
                if width > 1:
                    target += f"[{i}]"
                width = 1
            return ("~" if negate else "")+target, width

        def connect(text, bit=False):
            require(isinstance(text, str), f"{key}: expected a port reference", "E_PIN")
            parts = text.split("|")
            require(input_pin or len(parts) == 1, f"{key}: expression on output", "E_PIN")
            atoms = [atom(p.strip(), bit) for p in parts]
            require(len({w for _, w in atoms}) == 1, f"{key}: mixed pin widths", "E_PIN")
            return " | ".join(v for v, _ in atoms)

        for key, value in sorted(pins.items()):
            require(key not in result, f"duplicate physical pin {key}", "E_PIN")
            if isinstance(value, list):
                require(value, f"{key}: empty bit list", "E_PIN")
                result[key] = "{"+", ".join(connect(v, True) for v in reversed(value))+"}"
            else:
                result[key] = connect(value)
        for port, width in widths.items():
            for i in range(width):
                count = used[port, i]
                require(count and (input_pin or count == 1), f"{port}[{i}] has {count} connections", "E_PIN")
    return result


def lanes(b):
    """The single-register notation describes one input and one output."""
    if b["kind"] == "register":
        return {b["output"]: dict(data=b["data"], reset_value=b["reset_value"])}
    return b["lanes"]


def behavior(binding):
    b = binding["behavior"]
    inputs, outputs = binding["inputs"], binding["outputs"]
    require(isinstance(b, dict), "expected behavior table")
    if b.get("kind") == "combinational":
        fields(b, "kind dependencies")
        deps = b["dependencies"]
        require(isinstance(deps, dict) and deps.keys() == outputs.keys(), "missing output dependencies")
        for port, terms in deps.items():
            require(isinstance(terms, list) and all(isinstance(x, str) and x in inputs for x in terms)
                    and len(set(terms)) == len(terms), f"invalid dependencies for {port}")
        return
    common = "kind clock edge reset polarity priority"
    if b.get("kind") == "register":
        fields(b, common + " data output reset_value", "enable")
        require(match(NAME, b["output"]), "invalid register output")
    else:
        require(b.get("kind") == "pipeline", "unsupported behavior kind")
        fields(b, common + " lanes", "enable")
        require(1 <= binding["latency"] <= MAX_WIDTH
                and binding["state_bits"] == binding["latency"] * sum(outputs.values()) <= MAX_WIDTH,
                "invalid pipeline latency or state size")
    require(b["edge"] in ("rising", "falling") and b["polarity"] in ("high", "low")
            and b["priority"] == "reset", "invalid edge, reset polarity or priority")
    ports = [b[k] for k in ("clock", "reset", "enable") if k in b]
    require(all(match(NAME, p) and inputs.get(p) == 1 for p in ports), "invalid clock or control")
    paths = lanes(b)
    require(isinstance(paths, dict) and paths.keys() == outputs.keys(), "expected one lane per output")
    for output, lane in paths.items():
        fields(lane, "data reset_value")
        data, width = lane["data"], outputs[output]
        require(match(NAME, data) and inputs.get(data) == width, f"{output}: invalid data port or width")
        ports.append(data)
        r = lane["reset_value"]
        require(type(r) is int and 0 <= r and r.bit_length() <= width, f"{output}: invalid reset value")
    require(set(ports) == inputs.keys() and len(ports) == len(inputs), "missing or duplicate input role")


def binding(obj, files):
    fields(obj, "logical device cell parameters inputs outputs latency state_bits behavior input_pins output_pins",
           "model model_sha256 cell_parameters")
    require(match(rf"{NAME}\.{KEY}", obj["logical"]), "expected a logical library key and member")
    require(match(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", obj["device"]), "invalid device")
    require(match(NAME, obj["cell"]), "invalid physical cell identifier")
    require(("model" in obj) != ("model_sha256" in obj), "choose model or model_sha256", "E_MODEL")
    if "model" in obj:
        require(isinstance(obj["model"], str) and obj["model"] in files, "undeclared model file", "E_MODEL")
    else:
        require(match(r"[0-9a-f]{64}", obj["model_sha256"]), "invalid model digest", "E_MODEL")
    for role in ("inputs", "outputs", "parameters", "cell_parameters", "input_pins", "output_pins"):
        names(obj.get(role, {}), role)
    require(all(type(n) is int and n >= 0 for n in obj["parameters"].values()), "invalid Xumi parameter")
    require(all(literal(v) for v in obj.get("cell_parameters", {}).values()), "invalid cell parameter literal")
    require(all(type(obj[n]) is int and obj[n] >= 0 for n in ("latency", "state_bits")), "invalid latency or state")
    require(not obj["inputs"].keys() & obj["outputs"].keys() and obj["outputs"], "duplicate ports or no output")
    require(all(type(w) is int and 0 < w <= MAX_WIDTH for w in (*obj["inputs"].values(), *obj["outputs"].values())),
            "invalid port width")
    behavior(obj)
    pin_connections(obj)


def validate(bindings, files):
    """Validate all binding entries in one extension, without inspecting model contents."""
    names(bindings, "binding")
    for name, obj in sorted(bindings.items()):
        try:
            binding(obj, files)
        except ValueError as exc:
            raise ValueError(f"bindings.{name}: {exc}") from exc
