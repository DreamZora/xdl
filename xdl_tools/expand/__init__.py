"""Bounded build-time templates with ordinary XDL and topology source maps."""
from dataclasses import dataclass, field
from hashlib import sha256
import json
from keyword import iskeyword
from pathlib import Path
import re

from ..topology import repeat
from ..topology.source import map_digest
from .declarations import Shared, resolve
from .expr import NAME, decimal, expression, number, value

MAX_INPUT = 1 << 20
MAX_OUTPUT = 4 << 20
MAX_AXIS = 4096
MAX_WORK = 65536


@dataclass(frozen=True)
class Expansion:
    text: str
    template: str
    digest: str
    parameters: dict
    spans: list
    shared: dict[int, Shared] = field(default_factory=dict)

    def sidecar(self, filename: str) -> str:
        report = dict(version=1, file=filename, sha256=sha256(self.text.encode()).hexdigest(),
                      templates={self.template: self.digest}, parameters=self.parameters,
                      spans=self.spans)
        if self.shared:
            report["root_template"] = self.template
            report["declarations"] = [
                dict(key=d.key, line=d.line, source=d.source, parameters=list(d.parameters))
                for d in self.shared.values()
            ]
            report["templates"].update({d.source: d.digest for d in self.shared.values()})
            report["map_sha256"] = map_digest(report)
        return json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":"))+"\n"


@dataclass
class Statement:
    kind: str
    line: int
    argument: object
    axis: str = ""
    body: tuple = ()
    otherwise: tuple = ()


class Parser:
    def __init__(self, text, overrides):
        self.lines = text.split("\n")
        if self.lines[-1] == "":
            self.lines.pop()
        if len(self.lines) > 16384 or any(len(line) > 4096 for line in self.lines):
            raise ValueError("E_QUOTA: expected <=16384 lines of <=4096 characters")
        self.line = 0
        self.overrides = dict(overrides)
        self.params = {}

    def parse(self):
        body = self.block(())
        if self.line != len(self.lines):
            self.line += 1
            raise ValueError("E_TEMPLATE: unexpected #else or #end")
        extra = self.overrides.keys() - self.params.keys()
        if extra:
            raise ValueError(f"E_PARAM: unknown parameter {next(iter(extra))!r}")
        return body

    def block(self, axes, depth=0):
        if depth > 16 or len(axes) > 8:
            raise ValueError("E_QUOTA: at most 16 nested blocks and 8 dimensions")
        result = []
        started = False
        while self.line < len(self.lines):
            raw = self.lines[self.line]
            code, sep, comment = raw.partition("//")
            command = code.strip()
            if command in ("#else", "#end"):
                break
            self.line += 1
            line = self.line
            names = self.params.keys() | set(axes)
            param = re.fullmatch(rf"#param\s+({NAME})\s*=\s*(\S+)", command)
            loop = re.fullmatch(rf"#for\s+({NAME})\s+in\s+(.+)", command)
            test = re.fullmatch(r"#if\s+(.+)", command)
            if param:
                name, default = param.groups()
                if depth or started or name in names or iskeyword(name) or len(self.params) >= 64:
                    raise ValueError("E_PARAM: expected up to 64 unique parameters before the body")
                self.params[name] = number(self.overrides.get(name, decimal(default)))
            elif loop or test:
                started = True
                axis = loop[1] if loop else ""
                if axis in names or iskeyword(axis):
                    raise ValueError(f"E_STATIC: invalid or shadowed coordinate {axis!r}")
                arg = expression(loop[2] if loop else test[1], names, axes, condition=not loop)
                inner = (*axes, axis) if loop else axes
                body = self.block(inner, depth+1)
                otherwise = ()
                if test and self.at("#else"):
                    self.line += 1
                    otherwise = self.block(axes, depth+1)
                if not self.at("#end"):
                    raise ValueError(f"E_TEMPLATE: expected #end for line {line}")
                self.line += 1
                result.append(Statement("loop" if loop else "if", line, arg, axis, body, otherwise))
            elif command.startswith("#use ") or command.startswith("#use\t"):
                if depth:
                    raise ValueError("E_SHARE: #use cannot be conditional or repeated")
                started = True
                result.append(Statement("use", line, command))
            elif command.startswith("#"):
                raise ValueError(f"E_TEMPLATE: unsupported directive {command!r}")
            else:
                started |= bool(command)
                parts = re.split(r"\$\{([^{}]*)\}", code)
                if any("${" in part for part in parts[::2]):
                    raise ValueError("E_TEMPLATE: malformed interpolation")
                parts[1::2] = [expression(s, names, axes) for s in parts[1::2]]
                parts[-1] += sep + comment
                result.append(Statement("text", line, parts))
        return tuple(result)

    def at(self, directive):
        return (self.line < len(self.lines)
                and self.lines[self.line].partition("//")[0].strip() == directive)


class Renderer:
    def __init__(self):
        self.lines = []
        self.spans = []
        self.line = 0
        self.coordinates = {}
        self.remaining = MAX_WORK
        self.bytes = 0

    def charge(self, cost):
        self.remaining -= cost
        if self.remaining < 0:
            raise ValueError(f"E_QUOTA: exceeded {MAX_WORK} statements and iterations")

    def emit(self, line, origin):
        self.bytes += len(line.encode())
        if self.bytes > MAX_OUTPUT:
            raise ValueError(f"E_QUOTA: exceeded {MAX_OUTPUT} output bytes")
        self.lines.append(line)
        n = len(self.lines)
        self.spans.append(dict(start=n, end=n, **origin))

    def render(self, statements, parameters, bounds, shared):
        for item in statements:
            self.line = item.line
            self.coordinates = {k: parameters[k] for k in bounds}
            self.charge(1)
            if item.kind == "loop":
                size = value(item.argument, parameters, bounds)
                if size > MAX_AXIS:
                    raise ValueError(f"E_QUOTA: dimension {item.axis} exceeds {MAX_AXIS}")
                self.charge(size)
                for i in repeat(size):
                    self.render(item.body, parameters | {item.axis: i}, bounds | {item.axis: size}, shared)
            elif item.kind == "if":
                branch = item.body if value(item.argument, parameters, bounds) else item.otherwise
                self.render(branch, parameters, bounds, shared)
            elif item.kind == "use":
                decl = shared[item.line]
                self.charge(len(decl.lines))
                for n, text in enumerate(decl.lines, 1):
                    self.emit(text + "\n", dict(template=decl.source, line=n,
                              role=f"{decl.key}_{n}", axes=[], coordinate=[], use=item.line))
            else:
                line = "".join(part if isinstance(part, str) else str(value(part, parameters, bounds))
                               for part in item.argument) + "\n"
                self.emit(line, dict(line=item.line, role=f"line_{item.line}",
                                     axes=list(bounds), coordinate=list(self.coordinates.values())))


def expand(template: Path, parameters=None, *, root=Path("."), library_roots=()) -> Expansion:
    """Render a template with explicit declaration dependencies and no implicit search."""
    template = template.resolve(strict=True)
    name = template.relative_to(root.resolve()).as_posix()
    with template.open("rb") as handle:
        data = handle.read(MAX_INPUT+1)
    if len(data) > MAX_INPUT:
        raise ValueError(f"E_QUOTA: exceeded {MAX_INPUT} template bytes")
    text = data.decode("utf8").replace("\r\n", "\n")
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f\x85\u2028\u2029]", text):
        raise ValueError("E_TEMPLATE: unsupported control character or line break")
    parser = Parser(text, parameters if parameters is not None else {})
    renderer = Renderer()
    try:
        body = parser.parse()
        uses = [row for row in body if row.kind == "use"]
        shared = {}
        if uses:
            # Keep the diagnostic cursor on the directive being resolved.
            def requests():
                for row in uses:
                    renderer.line = row.line
                    yield row.line, row.argument

            renderer.line = uses[0].line
            shared = resolve(requests(), library_roots, root.resolve(), MAX_INPUT - len(data))
        renderer.render(body, parser.params, {}, shared)
        if not renderer.lines:
            raise ValueError("E_TEMPLATE: expansion is empty")
    except ValueError as exc:
        line = renderer.line or parser.line or 1
        raise ValueError(f"{name}:{line}: {exc} {renderer.coordinates}") from exc
    for span in renderer.spans:
        span.setdefault("template", name)
    return Expansion("".join(renderer.lines), name, sha256(data).hexdigest(),
                     parser.params, renderer.spans, shared)
