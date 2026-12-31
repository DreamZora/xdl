"""Bind record members to direct child data pins and verify actual Xumi exports."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..wiring import identifier, read_contract, require
from ..wiring.check import exports, location, verify
from . import Member, document


@dataclass(frozen=True)
class Wire:
    interface: str
    origin: str
    direction: str
    field: Member
    source: str
    target: str

    def label(self):
        return f"{self.origin} {self.interface}.{self.field.path} ({self.source} -> {self.target})"


def view(catalog, spec, at):
    keys = {"interface", "side", "definition", "pins"}
    require(isinstance(spec, dict) and spec.keys() == keys, at, f"expected {sorted(keys)}")
    interface, side, definition, pins = (spec[k] for k in ("interface", "side", "definition", "pins"))
    require(identifier(interface) and interface in catalog.interfaces, at, f"unknown interface {interface!r}")
    require(side in ("left", "right"), at, "expected left or right")
    require(isinstance(definition, str) and definition, at, "missing specialized definition")
    expected = {field.path for _, field in catalog.members(interface)}
    require(isinstance(pins, dict), at, "expected a field to pin map")
    require(pins.keys() == expected, at, f"missing or extra fields {sorted(pins.keys() ^ expected)}")
    require(all(identifier(pin) for pin in pins.values()), at, "expected pin names")
    require(len(set(pins.values())) == len(pins), at, "aliased pins")
    return spec


class Plan:
    def __init__(self, catalog, path):
        self.catalog, self.path = catalog, path
        doc, self.digest = document(path)
        require(isinstance(doc, dict) and doc.keys() == {"top", "views", "links"}
                and identifier(doc["top"]) and isinstance(doc["views"], dict)
                and isinstance(doc["links"], list) and doc["links"], path, "expected top, views and nonempty links")
        self.top, self.instances, self.wires = doc["top"], {}, {}
        views = {}
        for name, spec in doc["views"].items():
            require(identifier(name), path, f"bad view name {name!r}")
            views[name] = view(catalog, spec, f"{path}#/views/{name}")

        def endpoint(ref, side, at):
            require(isinstance(ref, str), at, "expected instance.view")
            site, _, name = ref.partition(".")
            require(identifier(site) and name in views, at, f"bad endpoint {ref!r}")
            spec = views[name]
            require(spec["side"] == side, at, f"{ref} must be on the {spec['side']}")
            definition = spec["definition"]
            require(self.instances.setdefault(f"{self.top}.{site}", definition) == definition,
                    at, f"conflicting definitions for {site}")
            return spec["interface"], {k: f"{site}.{v}" for k, v in spec["pins"].items()}

        for index, pair in enumerate(doc["links"]):
            at = f"{path}#/links/{index}"
            require(isinstance(pair, list) and len(pair) == 2, at, "expected [left, right]")
            interface, left = endpoint(pair[0], "left", at)
            other, right = endpoint(pair[1], "right", at)
            require(interface == other, at, f"different interfaces {interface} and {other}")
            for direction, member in catalog.members(interface):
                src, dst = (left, right) if direction == "forward" else (right, left)
                source, target = src[member.path], dst[member.path]
                require(target not in self.wires, at, f"duplicate driver for {target}")
                self.wires[target] = Wire(interface, at, direction, member, source, target)
        self.links = doc["links"]

    def _render(self, text):
        slots = {}
        for wire in self.wires.values():
            site, name = wire.target.split(".")
            origin = json.dumps(f"{wire.origin} {wire.interface}.{wire.field.path} {wire.field.origins[-1]}")
            slots.setdefault(site, []).append((origin, f"{name} = {wire.source}"))
        for site, args in slots.items():
            marker = "{{" + site + "}}"
            require(text.count(marker) == 1, site, "expected exactly one input slot")
            offset = text.index(marker)
            newline = "\n" + " " * (offset - text.rfind("\n", 0, offset) - 1)
            body = ("," + newline).join(f"// {comment}{newline}{arg}" for comment, arg in args)
            text = text.replace(marker, body)
        require("{{" not in text and "}}" not in text, self.path, "unused input slot")
        return text

    def check(self, top, intent, *, compiler, libs=(), params=(), images=(), libraries=()):
        identity = sha256(intent.read_bytes()).hexdigest()
        contract, layouts = read_contract(intent)
        require(contract.get("top") == self.top and isinstance(contract.get("checks"), dict),
                intent, f"expected independent checks for {self.top}")
        ir, mapping = exports(compiler, top, libs, params, images, libraries=libraries)
        require(ir.get("top") == self.top, top, f"expected project {self.top}")
        checks, members = {}, {}
        for wire in self.wires.values():
            field = wire.field
            label = f"{wire.label()} from {' -> '.join(field.origins)}"
            for role, ref in (("output", wire.source), ("input", wire.target)):
                site, name = ref.split(".")
                path = f"{self.top}.{site}"
                actual = mapping["paths"].get(path)
                require(actual == self.instances[path], label,
                        f"{path} expected {self.instances[path]}, got {actual}")
                unit = ir["definitions"][actual]
                pin = unit["signature"][role + "s"].get(name)
                require(pin, label, f"missing {role} {ref} in {actual}")
                pos = location(unit, pin["at"])
                kind = unit["signals"][name]["port_role"]
                require(pin["type"] == field.kind and kind == "data", label,
                        f"{ref} at {pos} expected data {field.kind}, got {kind} {pin['type']}")
                key = f"{self.top}.{ref}"
                checks[key] = [role, field.width]
                if role == "input":
                    checks[key].append(wire.source)
                    require(key in contract["checks"], label, f"{intent} missing independent check for {key}")
                    rule = contract["checks"][key]
                    require(rule == checks[key], label,
                            f"{intent}#/checks/{key} expected {rule}, plan has {checks[key]}")
            members[wire.target] = dict(interface=wire.interface, link=wire.origin, direction=wire.direction,
                                        source=wire.source, field=field.public())
        try:
            report = verify(dict(top=self.top, instances=self.instances, checks=checks), {}, ir, mapping)
            verify(contract, layouts, ir, mapping)
        except ValueError as error:
            raise ValueError(f"{self.path} against {intent}: {error}") from error
        for path, expected in ((self.catalog.path, self.catalog.digest), (self.path, self.digest),
                               (intent, identity)):
            require(sha256(path.read_bytes()).hexdigest() == expected, path, "declaration changed during check")
        return dict(format="xumi-connections-v1", catalog=self.catalog.digest, plan=self.digest,
                    intent=dict(path=str(intent), sha256=identity),
                    links=self.links, members=members, **report)

    def connect(self, template, intent, **project):
        """Only release generated source when the actual specialization passes both checks."""
        text = self._render(template.read_text(encoding="utf-8"))
        with TemporaryDirectory() as tmp:
            top = Path(tmp) / (self.top + ".xum")
            top.write_text(text, encoding="utf-8")
            try:
                self.check(top, intent, **project)
            except ValueError as error:
                raise ValueError(str(error).replace(str(top), f"{template} (expanded)")) from error
        return text
