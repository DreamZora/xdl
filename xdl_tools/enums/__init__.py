"""Checked finite decoder descriptions. No XDL text is accepted inside a declaration."""

from hashlib import sha256
import json
import re


class EnumError(ValueError):
    """Stable category and JSON pointer for declaration and verification failures."""

    def __init__(self, code, pointer, message):
        self.code, self.pointer = code, pointer
        super().__init__(f"{code} #{pointer}: {message}")


def _object(pairs):
    unique = {}
    for name, value in pairs:
        if name in unique:
            raise EnumError("E_DUP", "", f"duplicate JSON key {name!r}")
        unique[name] = value
    return unique


def _fields(obj, at, *fields):
    if not isinstance(obj, dict) or set(obj) != set(fields):
        raise EnumError("E_SHAPE", at, f"expected exactly {fields}")


def _name(name, at):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Z][a-zA-Z0-9_]{0,47}", name):
        raise EnumError("E_NAME", at, "expected an ASCII name starting in A-Z, up to 48 characters")
    return name


def _integer(value, at, low, high):
    if type(value) is not int or not low <= value <= high:
        raise EnumError("E_RANGE", at, f"expected an integer in [{low}, {high}]")
    return value


def _validate(spec):
    _fields(spec, "", "version", "module", "width", "result_width", "members", "arms", "invalid")
    _integer(spec["version"], "/version", 1, 1)
    _name(spec["module"], "/module")
    width = _integer(spec["width"], "/width", 1, 64)
    maximum = (1 << _integer(spec["result_width"], "/result_width", 1, 64)) - 1
    members = spec["members"]
    if not isinstance(members, dict) or not 1 <= len(members) <= 64:
        raise EnumError("E_SHAPE", "/members", "expected 1 to 64 named members")
    names = {}
    for name, code in members.items():
        _name(name, "/members")
        at = f"/members/{name}"
        _integer(code, at, 0, (1 << width) - 1)
        if code in names:
            raise EnumError("E_ENCODING", at, f"code {code} already used by {names[code]}")
        names[code] = name

    arms = spec["arms"]
    if not isinstance(arms, list):
        raise EnumError("E_SHAPE", "/arms", "expected an array")
    owners = {}
    for index, arm in enumerate(arms):
        at = f"/arms/{index}"
        _fields(arm, at, "when", "value")
        _integer(arm["value"], at + "/value", 0, maximum)
        if not isinstance(arm["when"], list) or not arm["when"]:
            raise EnumError("E_SHAPE", at + "/when", "expected nonempty array")
        for pos, name in enumerate(arm["when"]):
            loc = f"{at}/when/{pos}"
            if _name(name, loc) not in members:
                raise EnumError("E_MEMBER", loc, f"undeclared member {name}")
            if name in owners:
                raise EnumError("E_OVERLAP", loc, f"{name} already covered in /arms/{owners[name]}")
            owners[name] = index
    missing = sorted(members.keys() - owners.keys())
    if missing:
        raise EnumError("E_MISSING", "/arms", "uncovered members " + ", ".join(missing))

    policy = spec["invalid"]
    if isinstance(policy, dict) and set(policy) == {"as"}:
        name = _name(policy["as"], "/invalid/as")
        if name not in members:
            raise EnumError("E_MEMBER", "/invalid/as", f"undeclared fallback {name}")
        pos = owners[name]
        return arms[pos]["value"], ["/invalid/as", f"/arms/{pos}/value"]
    _fields(policy, "/invalid", "value")
    return _integer(policy["value"], "/invalid/value", 0, maximum), ["/invalid/value"]


def generate(raw: bytes) -> tuple[bytes, bytes]:
    """Return ordinary XDL and a deterministic map keyed by one-based XDL line."""
    if len(raw) > 65536:
        raise EnumError("E_SIZE", "", "maximum declaration size is 65536 bytes")
    try:
        spec = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except EnumError:
        raise
    except (ValueError, RecursionError) as error:
        raise EnumError("E_JSON", "", str(error)) from error
    fallback, origins = _validate(spec)
    lines, pointers = [], {}

    def emit(text, *locations):
        lines.append(text)
        pointers[str(len(lines))] = list(locations)

    module, w, rw = spec["module"], spec["width"], spec["result_width"]
    emit(f"module {module}(in code: uint[{w}], out value: uint[{rw}], out invalid: bit) {{",
         "/module", "/width", "/result_width")
    tests = []
    for name, code in sorted(spec["members"].items(), key=lambda item: item[1]):
        tests.append(f"hit_{name}")
        emit(f"    let hit_{name} = code == {code}", f"/members/{name}")
    emit(f"    drive invalid = !({' | '.join(tests)})", "/members")
    emit("    drive value =", "/arms", "/invalid")
    for index, arm in enumerate(spec["arms"]):
        condition = " | ".join("hit_" + name for name in arm["when"])
        emit(f"        ({condition}) ? {arm['value']} :", f"/arms/{index}",
             *(f"/members/{name}" for name in arm["when"]))
    emit(f"        {fallback}", *origins)
    emit("}", "/module")
    source = ("\n".join(lines) + "\n").encode()
    metadata = dict(format="xdl.enum.v1", module=module, spec_sha256=sha256(raw).hexdigest(),
                    xdl_sha256=sha256(source).hexdigest(), lines=pointers)
    return source, (json.dumps(metadata, indent=2) + "\n").encode()


def verify(raw: bytes, source: bytes, metadata: bytes) -> None:
    """Rebuild from the declaration, checking both products byte-for-byte."""
    expected, trace = generate(raw)
    if expected != source:
        raise EnumError("E_STALE_SOURCE", "", "generated XDL differs")
    if trace != metadata:
        raise EnumError("E_STALE_MAP", "", "declaration or map differs")
