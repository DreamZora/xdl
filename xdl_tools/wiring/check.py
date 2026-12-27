"""Check declared endpoints and driver trees against current XDL compiler exports."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from . import require


def exports(compiler, top, libs=(), params=(), images=(), *, libraries=()):
    libs = list(libs)
    command = [compiler, top]
    for option, values in (("--lib", libs), ("-P", params), ("--image", images),
                           ("--library", libraries)):
        for value in values:
            command.extend([option, value])

    def digest():
        return {str(p): sha256(Path(p).read_bytes()).hexdigest() for p in sources}

    def emit(fmt):
        result = subprocess.run([*command, "--emit", fmt], text=True, capture_output=True)
        if result.returncode:
            raise ValueError(result.stderr.strip() or f"compiler failed to emit {fmt}")
        return json.loads(result.stdout)

    sources = [top, *libs]
    if libraries:
        # Include the resolved manifests and private dependencies in both snapshots.
        declared = {entry["path"]: entry["sha256"] for entry in emit("sources")["files"]}
        require(all(str(path) in declared for path in sources), top, "missing project input")
        sources = list(declared)
        require(declared == digest(), "sources", "changed while resolving libraries")
    before = digest()
    ir, mapping = emit("ir"), emit("map")
    require(before == mapping["sources"] == digest(), "sources", "changed while compiling")
    return ir, mapping


def location(unit, at):
    return f"{unit['source']}:{at['line']}:{at['column']}-{at['end_column']}"


# Role in the contract, role in hardware IR, role in the RTL map.
ROLES = {"input": ("input", "input"), "output": ("output", "output"),
         "drive": ("output", "output"), "bind": ("wire", "let"),
         "next": ("register", "reg")}


class Project:
    def __init__(self, ir, mapping, layouts):
        if ir["format"] == "xdl-ir-v1":
            ir = {"top": ir["module"], "definitions": {ir["module"]: ir}, "format": "xdl-project-v1"}
        require(ir["format"] == "xdl-project-v1" and mapping["format"] == "xdl-rtl-map-v1",
                "exports", "expected v1 project IR and RTL map")
        self.top = ir["top"]
        require(self.top == mapping["top"], self.top, "inconsistent top")
        self.definitions = ir["definitions"]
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
        return self.definitions[name], self.mapping["definitions"][name]

    def ref(self, scope, ref):
        # An instance output at the call site points back to the actual formal.
        path, _, name = f"{scope}.{ref}".rpartition(".")
        unit, _ = self.unit(path)
        signal = unit["signals"].get(name)
        if not signal:
            return f"{path}.{name} (missing)"
        return f"{path}.{name} ({location(unit, signal['at'])})"

    def compare(self, scope, index, want, where, refs):
        unit, _ = self.unit(scope)
        node = unit["nodes"][index]
        here = f"{where}, expression at {location(unit, node['at'])}"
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
            if got != want:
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
                self.compare(scope, child, expr, where, refs)

    def check(self, target, rule):
        path, _, name = target.rpartition(".")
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
                require(refs == expected, where, f"expected control {expected}, got {refs}")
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
                self.compare(scope, driver, expected[0], where, refs)
            require(binding["references"] == refs, where,
                    f"expected references {refs}, got {binding['references']} in RTL map")
            report["references"] = [self.ref(scope, ref) for ref in refs]
        return report


def verify(spec, layouts, ir, mapping):
    project = Project(ir, mapping, layouts)
    require(spec.get("top") == project.top, "top", f"expected {spec.get('top')}, got {project.top}")
    instances, checks, complete = (spec.get("instances", {}), spec.get("checks"),
                                   spec.get("complete", []))
    require(isinstance(instances, dict) and isinstance(checks, dict) and checks
            and isinstance(complete, list), project.top, "expected instances, nonempty checks, complete list")
    for path, wanted in instances.items():
        unit, _ = project.unit(path)
        got = mapping["paths"][path]
        require(got == wanted, path, f"expected {wanted}, got {got} at {location(unit, unit['at'])}")
    for path in complete:
        require(isinstance(path, str) and (path in instances or path == project.top),
                path, "missing instance contract")
        unit, _ = project.unit(path)
        for pin, signal in unit["signals"].items():
            if signal["direction"]:
                target = f"{path}.{pin}"
                require(target in checks, target, f"missing {signal['direction']} contract at "
                        f"{location(unit, signal['at'])}")
    fields = {key: dict(low=f.low, high=f.high, mask=hex(f.mask), origin=f.origin)
              for key, f in project.fields.items()}
    return dict(top=project.top, sources=mapping["sources"], instances=instances,
                complete=complete, fields=fields,
                checked={name: project.check(name, rule) for name, rule in checks.items()})
