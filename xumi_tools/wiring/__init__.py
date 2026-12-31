"""Explicit Xumi layout and wiring contracts. No protocol defaults."""
from dataclasses import dataclass
import json
from pathlib import Path
import re


def require(condition, where, reason):
    if not condition:
        raise ValueError(f"{where}: {reason}")


def identifier(name):
    return isinstance(name, str) and re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", name)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "JSON", f"duplicate key {key!r}")
        result[key] = value
    return result


@dataclass(frozen=True)
class Field:
    name: str
    low: int
    width: int
    word_width: int
    origin: str

    @property
    def high(self):
        return self.low + self.width - 1

    @property
    def mask(self):
        return ((1 << self.width) - 1) << self.low

    def extract(self, word):
        if self.width == 1:
            return ["bit_at", self.low, word]
        return ["slice", self.high, self.low, word]


def layout(spec, origin):
    """Declare all bits explicitly, including reserved positions, low to high."""
    require(isinstance(spec, dict) and spec.keys() == {"width", "fields"},
            origin, "expected width and fields")
    width, rows = spec["width"], spec["fields"]
    require(type(width) is int and 1 <= width <= 4096, origin, "expected width 1..4096")
    require(isinstance(rows, list) and rows, origin, "expected nonempty fields")
    fields = {}
    offset = 0
    for index, row in enumerate(rows):
        at = f"{origin}/fields/{index}"
        require(isinstance(row, list) and len(row) == 3, at, "expected [name, low, width]")
        name, low, size = row
        require(identifier(name), at, f"invalid field name {name!r}")
        require(name not in fields, at, f"duplicate field {name}")
        require(type(low) is int and type(size) is int and low >= 0 and size > 0,
                at, f"invalid low or width for {name}")
        require(low == offset, at, f"{name} overlap, gap or wrong order, expected low {offset}, got {low}")
        offset += size
        require(offset <= width, at, f"{name} extends beyond bit {width-1}")
        fields[name] = Field(name, low, size, width, at)
    require(offset == width, origin, f"missing bits {width-1}..{offset}")
    return fields


def read_contract(path: Path):
    spec = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    keys = {"top", "instances", "checks", "complete", "layouts", "links"}
    require(isinstance(spec, dict) and spec.keys() <= keys, path, f"allowed keys {sorted(keys)}")
    layouts = {}
    require(isinstance(spec.get("layouts", {}), dict), path, "expected layouts object")
    for name, definition in spec.get("layouts", {}).items():
        require(identifier(name), path, f"invalid layout name {name!r}")
        layouts[name] = layout(definition, f"{path}#/layouts/{name}")
    return spec, layouts


def _packed(names):
    if len(names) == 1:
        return f"value_{names[0]}"
    mid = len(names) // 2
    return f"cat({_packed(names[mid:])}, {_packed(names[:mid])})"


def generate(name, fields, *, types=None):
    """Emit independent pack and unpack paths. No implicit register updates."""
    def kind(width):
        return "bit" if width == 1 else f"uint[{width}]"

    if types is None:
        types = {pin: kind(field.width) for pin, field in fields.items()}
    require(types.keys() == fields.keys(), name, "expected one type per field")
    first_type = next(iter(types.values()))
    width = next(iter(fields.values())).word_width
    word = kind(width)
    if word == "bit" and first_type != "bit":
        word = "uint[1]"
    ports = [f"in raw_word: {word}", f"out packed_word: {word}"]
    packed = _packed(list(fields))
    if len(types) == 1 and first_type == f"sint[{width}]":
        packed = f"as_uint({packed})"
    body = [f"    drive packed_word = {packed}"]
    for field in fields.values():
        pin, size, low = field.name, field.width, field.low
        typ = types[pin]
        require(typ in (kind(size), f"uint[{size}]", f"sint[{size}]"), field.origin,
                "field type and width differ")
        ports += [f"in value_{pin}: {typ}", f"out read_{pin}: {typ}",
                  f"out mask_{pin}: {word}"]
        extract = (f"bit_at(raw_word, {low})" if typ == "bit"
                   else f"slice(raw_word, {field.high}, {low})")
        if typ == f"sint[{size}]":
            extract = f"as_sint({extract})"
        body += [f"    // {json.dumps(field.origin)} [{field.high}:{low}]",
                 f"    drive read_{pin} = {extract}", f"    drive mask_{pin} = {field.mask}"]
    return f"module Layout_{name}(\n    " + ",\n    ".join(ports) + "\n) {\n" + "\n".join(body) + "\n}\n"
