"""Expand only named instance inputs. All state and routing stay in the Xumi template."""
from dataclasses import dataclass
import re

from xumi_tools.wiring import identifier, require
from xumi_tools.wiring.check import location, verify


@dataclass(frozen=True)
class Shape:
    name: str
    forward: dict[str, str]
    reverse: dict[str, str]

    def __post_init__(self):
        require(self.forward or self.reverse, self.name, "empty interface")
        require(not self.forward.keys() & self.reverse.keys(), self.name, "field has two directions")
        for field, kind in (self.forward | self.reverse).items():
            require(identifier(field) and isinstance(kind, str) and
                    re.fullmatch(r"bit|uint\[[1-9][0-9]*\]", kind),
                    self.name, f"invalid field {field} or data type {kind}")


@dataclass(frozen=True)
class End:
    site: str
    pins: dict[str, str] | None = None  # None requests exact same-name binding.

    def resolve(self, shape):
        require(identifier(self.site), shape.name, f"invalid site {self.site!r}")
        fields = shape.forward.keys() | shape.reverse.keys()
        pins = {field: field for field in fields} if self.pins is None else self.pins
        require(pins.keys() == fields, self.site, f"missing or extra fields {sorted(pins.keys() ^ fields)}")
        require(all(identifier(pin) for pin in pins.values()), self.site, "expected data pin names")
        require(len(set(pins.values())) == len(fields), self.site, "aliased pins")
        return pins


@dataclass(frozen=True)
class Link:
    shape: Shape
    left: End
    right: End


@dataclass(frozen=True)
class Wire:
    group: str
    field: str
    kind: str
    source: str
    target: str


def expand(links):
    """The left side produces forward fields and consumes reverse fields."""
    wires = {}
    for i, link in enumerate(links):
        left, right, shape = link.left, link.right, link.shape
        a, b = left.resolve(shape), right.resolve(shape)
        for fields, sender, receiver, src, dst in (
                (shape.forward, left, right, a, b), (shape.reverse, right, left, b, a)):
            for name, kind in fields.items():
                source = f"{sender.site}.{src[name]}"
                target = f"{receiver.site}.{dst[name]}"
                require(target not in wires, target, "duplicate input driver")
                wires[target] = Wire(f"{shape.name}[{i}]", name, kind, source, target)
    require(wires, "links", "missing connections")
    return tuple(wires.values())


def render(template, wires):
    slots = {}
    for wire in wires:
        site, pin = wire.target.split(".")
        slots.setdefault(site, []).append(f"{pin} = {wire.source}")
    for site, args in slots.items():
        key = "{{" + site + "}}"
        require(template.count(key) == 1, site, "expected exactly one input slot")
        offset = template.index(key)
        column = offset - template.rfind("\n", 0, offset) - 1
        template = template.replace(key, (",\n" + " " * column).join(args))
    require("{{" not in template and "}}" not in template, "template", "unused input slot")
    return template


def verify_shape(wires, ir, mapping):
    """Audit physical types and generated connections in the actual specialization."""
    top, definitions = ir["top"], ir["definitions"]
    instances = definitions[top]["instances"]
    checks, origins = {}, {}
    for wire in wires:
        positions = {}
        for ref, direction in ((wire.source, "outputs"), (wire.target, "inputs")):
            site, name = ref.split(".")
            label = f"{wire.group}.{wire.field} {top}.{ref}"
            require(site in instances, label, "unknown site")
            unit = definitions[instances[site]["definition"]]
            pin = unit["signature"][direction].get(name)
            require(pin, label, f"missing pin in {direction} of {unit['module']}")
            pos = location(unit, pin["at"])
            role = unit["signals"][name]["port_role"]
            require(pin["type"] == wire.kind and role == "data", label,
                    f"expected data {wire.kind} at {pos}, got {role} {pin['type']}")
            positions[direction] = pos
            if direction == "inputs":
                checks[f"{top}.{ref}"] = ["input", pin["width"], wire.source]
            else:
                checks[f"{top}.{ref}"] = ["output", pin["width"]]
        origins[wire.target] = dict(group=wire.group, field=wire.field, source=wire.source, **positions)
    report = verify(dict(top=top, checks=checks), {}, ir, mapping)
    for name, entry in origins.items():
        entry["actual"] = report["checked"][f"{top}.{name}"]["expression"]
    return origins
