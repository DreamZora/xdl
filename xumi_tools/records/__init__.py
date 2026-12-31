"""Shared typed records, LSB-first packed layouts and directional interfaces."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

from ..wiring import Field, generate, identifier, layout, require, unique


def document(path):
    data = path.read_bytes()
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=unique), sha256(data).hexdigest()
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


@dataclass(frozen=True)
class Member:
    path: str
    kind: str
    low: int
    width: int
    origins: tuple[str, ...]

    @property
    def pin(self):
        return self.path.replace(".", "_").replace("[", "_").replace("]", "")

    def public(self):
        return dict(path=self.path, pin=self.pin, type=self.kind, low=self.low,
                    high=self.low + self.width - 1, origins=list(self.origins))


def flatten(records, name, root, cache, trail=()):
    """Resolve custom types before validating each containing layout."""
    where = f"{root}#/records/{name}"
    require(name not in trail, where, f"recursive record {' -> '.join((*trail, name))}")
    require(len(trail) < 64, where, "record nesting exceeds 64 levels")
    if name in cache:
        return cache[name]
    definition = records[name]
    require(isinstance(definition, dict) and definition.keys() == {"width", "fields"}
            and isinstance(definition["fields"], list), where, "expected width and fields")
    rows, groups = [], []
    for index, row in enumerate(definition["fields"]):
        at = f"{where}/fields/{index}"
        require(isinstance(row, list) and len(row) in (3, 4), at, "expected [name, low, type, count?]")
        key, low, kind, *repeat = row
        count = repeat[0] if repeat else 1
        require(type(count) is int and 1 <= count <= 4096, at, "expected count 1..4096")
        require(isinstance(kind, str), at, "expected a type name")
        if kind in records:
            children = flatten(records, kind, root, cache, (*trail, name))
            size = records[kind]["width"]
        else:
            match = re.fullmatch(r"bit|[su]int\[([1-9][0-9]{0,3})\]", kind)
            require(match, at, f"unknown data type {kind!r}")
            size = int(match[1] or 1)
            children = None
        rows.append([key, low, size * count])
        groups.append((at, key, low, kind, size, children, count, bool(repeat)))

    # Bound the full expansion, including repeats, before allocating any leaves.
    layout(dict(width=definition["width"], fields=rows), where)
    result = {}
    for at, key, low, kind, size, children, count, indexed in groups:
        for i in range(count):
            prefix = f"{key}[{i}]" if indexed else key
            start = low + i * size
            if children is None:
                leaves = [Member(prefix, kind, start, size, (at,))]
            else:
                leaves = [Member(f"{prefix}.{c.path}", c.kind, start + c.low, c.width,
                                 (at, *c.origins)) for c in children]
            for leaf in leaves:
                require(len(leaf.origins) <= 64, at, "record nesting exceeds 64 levels")
                require(leaf.pin not in result, at, f"ambiguous flat pin {leaf.pin}")
                result[leaf.pin] = leaf
    cache[name] = tuple(result.values())
    return cache[name]


class Catalog:
    """A file of reusable records and interfaces, independent of caller naming."""
    def __init__(self, path):
        doc, self.digest = document(path)
        self.path = path
        require(isinstance(doc, dict) and doc.keys() <= {"records", "interfaces"}
                and isinstance(doc.get("records"), dict) and doc["records"], path,
                "expected records and optional interfaces")
        records = doc["records"]
        self.records = {}
        for name in records:
            require(identifier(name) and name not in ("bit", "uint"), path, f"bad record name {name!r}")
        for name in records:
            flatten(records, name, path, self.records)
        self.interfaces = doc.get("interfaces", {})
        require(isinstance(self.interfaces, dict), path, "expected interfaces object")
        for name, spec in self.interfaces.items():
            where = f"{path}#/interfaces/{name}"
            require(identifier(name) and isinstance(spec, dict) and "forward" in spec
                    and spec.keys() <= {"forward", "reverse"}, where, "expected forward and optional reverse")
            for kind in spec.values():
                require(isinstance(kind, str) and kind in self.records, where, f"unknown record {kind!r}")
            names = [m.path for _, m in self.members(name)]
            require(len(set(names)) == len(names), where, "field has two directions")

    def members(self, name):
        for direction in ("forward", "reverse"):
            record = self.interfaces[name].get(direction)
            if record:
                for member in self.records[record]:
                    yield direction, member

    def public(self):
        records = {name: dict(width=sum(m.width for m in members),
                              members=[m.public() for m in members])
                   for name, members in self.records.items()}
        interfaces = {name: dict(records=spec, origin=f"{self.path}#/interfaces/{name}",
                                 members=[dict(direction=d, **m.public()) for d, m in self.members(name)])
                      for name, spec in self.interfaces.items()}
        return dict(format="xumi-records-v1", source=str(self.path), sha256=self.digest,
                    records=records, interfaces=interfaces)

    def codec(self, name):
        require(name in self.records, self.path, f"unknown record {name}")
        members = self.records[name]
        width = sum(m.width for m in members)
        fields = {m.pin: Field(m.pin, m.low, m.width, width,
                               f"{m.path} {' -> '.join(m.origins)}") for m in members}
        return generate(name, fields, types={m.pin: m.kind for m in members})
