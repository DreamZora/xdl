"""Check declared endpoints and driver trees against current Xumi compiler exports."""
from hashlib import sha256
from itertools import chain
import json
from pathlib import Path
import re
import subprocess

from . import require
from ..ir import MODULE_FORMATS, PROJECT_FORMATS


def exports(compiler, top, libs=(), params=(), images=(), *, libraries=(), library_roots=(),
            notices=None):
    libs = list(libs)
    command = [compiler, top]
    for option, values in (("--lib", libs), ("--library", libraries),
                           ("--library-root", library_roots)):
        for value in values:
            command.extend([option, value])

    def digest():
        return {str(p): sha256(Path(p).read_bytes()).hexdigest() for p in sources}

    def emit(fmt):
        result = subprocess.run([*command, "--emit", fmt], text=True, capture_output=True)
        if result.returncode:
            raise ValueError(result.stderr.strip() or f"compiler failed to emit {fmt}")
        # Both exports specialize the same design. Retain each advisory once.
        if fmt == "map" and notices is not None:
            for line in result.stderr.splitlines():
                if re.fullmatch(r".+:[0-9]+:[0-9]+: NOTICE N_UNVERIFIED_PARAMS: .+", line):
                    notices.append(line)
        return json.loads(result.stdout)

    # Explicit path imports can pull in private dependencies even when the
    # caller supplied no library flags. Let xumi resolve the complete graph.
    sources = {entry["path"]: entry["sha256"] for entry in emit("sources")["files"]}
    require(all(str(path) in sources for path in [top, *libs]), top, "missing project input")
    require(sources == digest(), "sources", "changed while resolving libraries")
    # The inventory indexes headers only. Parameters and images are inputs
    # to the two elaborations, not accepted by --emit sources.
    for option, values in (("-P", params), ("--image", images)):
        for value in values:
            command.extend([option, value])
    ir, mapping = emit("ir"), emit("map")
    require(sources == mapping["sources"] == digest(), "sources", "changed while compiling")
    return ir, mapping


def location(unit, at):
    return f"{unit['source']}:{at['line']}:{at['column']}-{at['end_column']}"


def internal(path):
    """Accept literal coordinates as in Xumi, preserving old exported paths."""
    require(isinstance(path, str), "path", f"expected name, got {path!r}")
    return re.sub(r"(?:\[(?:0|[1-9][0-9]*)\])+",
                  lambda m: "$gen$" + m[0][1:-1].replace("][", "$"), path)


def display(path):
    return re.sub(r"\$gen\$([0-9]+(?:\$[0-9]+)*)",
                  lambda m: "[" + m[1].replace("$", "][") + "]", path)


# Role in the contract, role in hardware IR, role in the RTL map.
ROLES = {"input": ("input", "input"), "output": ("output", "output"),
         "drive": ("output", "output"), "bind": ("wire", "let"),
         "next": ("register", "reg")}


class Project:
    def __init__(self, ir, mapping, layouts):
        if ir["format"] in MODULE_FORMATS:
            self.top = ir["module"]
            self.definitions = {self.top: ir}
        else:
            require(ir["format"] in PROJECT_FORMATS, "exports", "unsupported project IR")
            self.top = ir["top"]
            self.definitions = ir["definitions"]
        require(mapping["format"] == "xumi-rtl-map-v1", "exports", "expected v1 RTL map")
        require(self.top == mapping["top"], self.top, "inconsistent top")
        self.mapping = mapping
        self.fields = {f"{name}.{pin}": f for name, group in layouts.items()
                       for pin, f in group.items()}

    def unit(self, path):
        require(isinstance(path, str), "path", f"expected instance path, got {path!r}")
        parts = path.split(".")
        require(parts[0] == self.top, path, f"expected root {self.top}")
        name = self.top
        for item in parts[1:]:
            parent = self.definitions[name]
            inst = parent.get("instances", {}).get(item)
            require(inst, path, f"missing instance {item} in {name}")
            name = inst["definition"]
        require(self.mapping["paths"].get(path) == name, path, f"expected mapping to {name}")
        unit, mapped = self.definitions[name], self.mapping["definitions"][name]
        require(unit["source"] == mapped["source"], path, "inconsistent source files")
        require(unit.get("interface_pins", {}) == mapped.get("interface_pins", {}),
                path, "inconsistent interface pins in IR and RTL map")
        return unit, mapped

    def endpoint(self, target):
        """Resolve a formal by its declared Xumi path, never by joining words with '_'."""
        path, _, pin = internal(target).rpartition(".")
        if path not in self.mapping["paths"] and "." in path:
            path, _, port = path.rpartition(".")
            unit, _ = self.unit(path)
            matches = [key for key, data in unit.get("interface_pins", {}).items()
                       if data["path"] == f"{port}.{pin}"]
            require(len(matches) == 1, target, "expected one declared interface field")
            pin = matches[0]
        return path, pin

    def describe(self, path, name):
        unit, _ = self.unit(path)
        field = unit.get("interface_pins", {}).get(name)
        label = field["path"] if field else name
        point = display(f"{path}.{label}")
        signal = unit["signals"].get(name)
        if not signal:
            return f"{point} (missing)"
        source = location(unit, signal["at"])
        if field:
            source += f", field at {location(unit, field['field_at'])}"
        return f"{point} ({source})"

    def ref(self, scope, ref):
        # An instance output at the call site points back to the actual formal.
        return self.describe(*self.endpoint(f"{scope}.{ref}"))

    def interface(self, scope, port, *, upstream):
        """Resolve one side of a connection as observed in the calling module."""
        child, _, local = internal(port).rpartition(".")
        require("." not in child and local and not port.startswith("."), port,
                "expected a local interface or a direct child's interface")
        path = f"{scope}.{child}" if child else scope
        unit, _ = self.unit(path)
        # At the containing boundary, a sink supplies data to this scope.
        provides = upstream if child else not upstream
        role = "source" if provides else "sink"
        fields = {}
        for key, meta in unit.get("interface_pins", {}).items():
            name, _, member = meta["path"].partition(".")
            if local != name:
                continue
            where = self.describe(path, key)
            require(meta["role"] == role, where, f"expected {role}, got {meta['role']}")
            signal = unit["signals"][key]
            sends = signal["direction"] == ("output" if child else "input")
            if child and sends:
                self.check(display(f"{path}.{meta['path']}"), ["output", signal["width"]], (path, key))
            fields[member] = (sends, signal["type"], signal["width"])
        require(fields, display(f"{scope}.{port}"), "missing interface at " + location(unit, unit["at"]))
        return fields

    def linked(self, links):
        """Turn an explicit interface pair into checks for both directions."""
        for label, pairs in links.items():
            scope = internal(label)
            self.unit(scope)
            require(isinstance(pairs, list) and pairs, label, "expected nonempty interface pairs")
            for i, pair in enumerate(pairs):
                where = f"links/{label}/{i}"
                require(isinstance(pair, list) and len(pair) == 2, where, "expected [from, to]")
                left, right = pair
                first = self.interface(scope, left, upstream=True)
                second = self.interface(scope, right, upstream=False)
                if first.keys() != second.keys():
                    extra = sorted(first.keys() ^ second.keys())[0]
                    found, missing = (left, right) if extra in first else (right, left)
                    raise ValueError(f"{where}: {self.ref(scope, f'{found}.{extra}')} "
                                     f"has no matching field on {missing}")
                for field, (sends, kind, width) in first.items():
                    a, b = f"{left}.{field}", f"{right}.{field}"
                    if second[field] != (not sends, kind, width):
                        raise ValueError(f"{where}: incompatible direction or type: "
                                         f"{self.ref(scope, a)} {first[field]}, "
                                         f"{self.ref(scope, b)} {second[field]}")
                    source, target = (a, b) if sends else (b, a)
                    role = "input" if target.count(".") == 2 else "drive"
                    yield display(f"{scope}.{target}"), [role, width, ["origin", source]]

    def origin(self, scope, index, want, where, refs):
        """Check each layer of let bindings without using a Python frame per wire."""
        unit, _ = self.unit(scope)
        pending = []
        self.compare(scope, index, want, where, refs, pending)
        through = {}
        # No acyclic local path can visit more wires than the module has signals.
        for _ in unit["signals"]:
            if not pending:
                return through
            layer, pending = pending, []
            for name, expr, at in layer:
                alias = display(f"{scope}.{name}")
                rule = ["bind", unit["signals"][name]["width"], expr]
                site = f"{where}, expression at {location(unit, at)} via {alias}"
                through[alias] = self.check(site, rule, (scope, name), pending=pending)
        require(not pending, where, "cycle in local bindings")
        return through

    def compare(self, scope, index, want, where, refs, pending=None):
        unit, _ = self.unit(scope)
        node = unit["nodes"][index]
        here = f"{where}, expression at {location(unit, node['at'])}"
        if pending is not None and node["op"] == "ref":
            name = node["signal"]
            signal = unit["signals"][name]
            if signal["role"] == "wire":
                # Retain this hop in its own map entry. The outer map still
                # references the actual intermediate, not its transitive roots.
                refs.append(name)
                pending.append((name, want, node["at"]))
                return
        if isinstance(want, list) and want and want[0] in ("field", "mask"):
            mask = want[0] == "mask"
            require(len(want) == (2 if mask else 3) and isinstance(want[1], str)
                    and want[1] in self.fields, here, f"bad field reference {want!r}")
            field = self.fields[want[1]]
            here += f" from {want[1]} ({field.origin})"
            if mask:
                require(node["width"] == field.word_width, here, f"expected {field.word_width}-bit mask")
                want = field.mask
            else:
                if node["op"] in ("slice", "bit_at"):
                    actual = unit["nodes"][node["args"][0]]["width"]
                    require(actual == field.word_width, here,
                            f"expected {field.word_width}-bit field container, got {actual}")
                want = field.extract(want[2])

        op = node["op"]
        if op == "ref":
            got = node["signal"]
            if (not isinstance(want, str) or
                    self.endpoint(f"{scope}.{want}") != self.endpoint(f"{scope}.{got}")):
                expected = self.ref(scope, want) if isinstance(want, str) else repr(want)
                raise ValueError(f"{here}: expected {expected}, got {self.ref(scope, got)}")
            refs.append(got)
        elif op == "const":
            require(type(want) is int and want == node["value"], here,
                    f"expected {want!r}, got {node['value']}")
        else:
            head = [op]
            if op == "slice":
                head += [node["low"] + node["width"] - 1, node["low"]]
            elif op == "bit_at":
                head.append(node["low"])
            require(isinstance(want, list) and want[:len(head)] == head
                    and all(type(v) is int for v in want[1:len(head)])
                    and len(want) == len(head) + len(node["args"]), here,
                    f"expected {want!r}, got {head} (arity {len(node['args'])})")
            for child, expr in zip(node["args"], want[len(head):]):
                self.compare(scope, child, expr, where, refs, pending)

    def check(self, target, rule, endpoint=None, *, pending=None):
        path, name = endpoint or self.endpoint(target)
        unit, mapped = self.unit(path)
        signal = unit["signals"].get(name)
        require(signal and name in mapped["signals"], target, "missing signal or pin")
        source = location(unit, signal["at"])
        where = f"{target} declared at {source}"
        require(isinstance(rule, list) and len(rule) in (2, 3) and rule[0] in ROLES,
                where, "expected [role, width, optional expression]")
        role, width, *expected = rule
        need_expr = role in ("drive", "bind", "next") or (role == "input" and path != self.top)
        require(bool(expected) == need_expr and type(width) is int and width > 0,
                where, "invalid width or expression count")
        meta = mapped["signals"][name]
        kinds = (signal["role"], meta["role"])
        require(kinds == ROLES[role], where, f"expected {role}, got IR/map roles {kinds}")
        require(signal["width"] == width and (meta["msb"], meta["lsb"]) == (width-1, 0),
                where, f"expected width {width}, got IR {signal['width']} map [{meta['msb']}:{meta['lsb']}]")
        report = dict(role=role, width=width, declaration=source)
        if field := unit.get("interface_pins", {}).get(name):
            report["field"] = dict(path=field["path"], role=field["role"],
                                   declaration=location(unit, field["field_at"]))
        require(location(mapped, meta["source"]) == source, where, "inconsistent source positions")
        scope, driver, refs = path, None, []
        if role in ("input", "output", "drive") and path != self.top:
            direction = signal["direction"]
            scope, _, site = path.rpartition(".")
            parent, caller = self.unit(scope)
            instance = parent["instances"][site]
            call = caller["instances"][site]
            pin = call["pins"].get(name)
            require(pin and pin["direction"] == direction and call["definition"] == instance["definition"],
                    where, f"expected {direction} pin in {location(caller, call['source'])}")
            report["binding"] = location(caller, pin["source"])
            if direction == "output":
                wire = f"{site}.{name}"
                require(instance["outputs"][name] == pin["wire"] == wire, where, f"expected {wire}")
            elif name in instance["controls"]:
                refs.append(instance["controls"][name])
                require(refs == expected, f"{where}, binding at {report['binding']}",
                        f"expected control {expected}, got {refs}")
            else:
                driver = instance["inputs"][name]
            binding, position = pin, pin.get("actual")
        if need_expr and role != "input":
            scope = path
            driver, binding = signal[role], meta["drivers"][role]
            position = binding["source"]

        if need_expr:
            owner, _ = self.unit(scope)
            report["expression"] = location(owner, position)
            if driver is not None:
                require(owner["nodes"][driver]["at"] == position, where,
                        f"inconsistent expression position {report['expression']}")
                want = expected[0]
                if pending is None and isinstance(want, list) and want[:1] == ["origin"]:
                    require(len(want) == 2, where, "expected [origin, expression]")
                    report["through"] = self.origin(scope, driver, want[1], where, refs)
                else:
                    self.compare(scope, driver, want, where, refs, pending)
            require(binding["references"] == refs, where,
                    f"expected references {refs}, got {binding['references']} in RTL map")
            report["references"] = [self.ref(scope, ref) for ref in refs]
        return report


def verify(spec, layouts, ir, mapping):
    project = Project(ir, mapping, layouts)
    require(spec.get("top") == project.top, "top", f"expected {spec.get('top')}, got {project.top}")
    instances, checks, complete = (spec.get("instances", {}), spec.get("checks", {}),
                                   spec.get("complete", []))
    links = spec.get("links", {})
    require(isinstance(instances, dict) and isinstance(checks, dict) and isinstance(links, dict)
            and (checks or links) and isinstance(complete, list), project.top,
            "expected instances, nonempty checks or links, complete list")
    declared = set()
    for item, wanted in instances.items():
        path = internal(item)
        require(path not in declared, item, "duplicate instance contract")
        declared.add(path)
        unit, _ = project.unit(path)
        got = mapping["paths"][path]
        require(got == wanted, item, f"expected {wanted}, got {got} at {location(unit, unit['at'])}")
    endpoints = {}
    for target, rule in chain(checks.items(), project.linked(links)):
        key = project.endpoint(target)
        if key in endpoints:
            raise ValueError(f"{target}: also specified by {endpoints[key][0]}")
        endpoints[key] = (target, rule)
    for item in complete:
        path = internal(item)
        require(path in declared or path == project.top, item, "missing instance contract")
        unit, _ = project.unit(path)
        for pin, signal in unit["signals"].items():
            if signal["direction"]:
                target = unit.get("interface_pins", {}).get(pin, {}).get("path", pin)
                require((path, pin) in endpoints, f"{item}.{target}", f"missing {signal['direction']} contract at "
                        f"{location(unit, signal['at'])}")
    fields = {key: dict(low=f.low, high=f.high, mask=hex(f.mask), origin=f.origin)
              for key, f in project.fields.items()}
    return dict(top=project.top, sources=mapping["sources"], instances=instances,
                complete=complete, fields=fields,
                checked={name: project.check(name, rule, key)
                         for key, (name, rule) in endpoints.items()})
