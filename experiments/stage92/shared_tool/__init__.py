"""Stage 92 experiment. Only this entry point recognizes declaration fragments."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re

from xumi_tools.expand import MAX_INPUT, Expansion, Parser, Renderer, read_template
from .declarations import Shared, resolve
from .mapping import map_digest


@dataclass(frozen=True)
class SharedExpansion(Expansion):
    shared: dict[int, Shared]

    def sidecar(self, filename: str) -> str:
        plain = super().sidecar(filename)
        if not self.shared:
            return plain
        report = json.loads(plain)
        report["root_template"] = self.template
        report["declarations"] = [
            dict(key=d.key, line=d.line, source=d.source, parameters=list(d.parameters))
            for d in self.shared.values()
        ]
        report["templates"].update({d.source: d.digest for d in self.shared.values()})
        report["map_sha256"] = map_digest(report)
        return json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def parse(parser):
    # Reserve a nonempty text row for each directive. The ordinary parser
    # determines nesting and parameter order. Never splice by matching output.
    uses = {}
    for i, line in enumerate(parser.lines):
        command = line.partition("//")[0].strip()
        if re.match(r"#use[ \t]", command):
            uses[i + 1] = command
            parser.lines[i] = "_"
    body = parser.parse()
    top = {row.line for row in body if row.kind == "text"}
    for line in uses:
        if line not in top:
            parser.line = line
            raise ValueError("E_SHARE: #use cannot be conditional or repeated")
    return body, uses


def expand(template: Path, parameters=None, *, root=Path("."), library_roots=()):
    name, data, text = read_template(template, root)
    parser = Parser(text, parameters if parameters is not None else {})
    renderer = Renderer()

    def requests():
        for line, command in uses.items():
            renderer.line = line
            yield line, command

    try:
        body, uses = parse(parser)
        shared = {}
        if uses:
            renderer.line = next(iter(uses))
            shared = resolve(requests(), library_roots, root.resolve(), MAX_INPUT - len(data))
        for row in body:
            decl = shared.get(row.line)
            if decl is None:
                renderer.render((row,), parser.params, {})
                continue
            renderer.line, renderer.coordinates = row.line, {}
            renderer.charge(1 + len(decl.lines))
            for n, line in enumerate(decl.lines, 1):
                renderer.emit(line + "\n", dict(template=decl.source, line=n, role=f"{decl.key}_{n}",
                                               axes=[], coordinate=[], use=row.line))
        if not renderer.lines:
            raise ValueError("E_TEMPLATE: expansion is empty")
    except ValueError as exc:
        line = renderer.line or parser.line or 1
        raise ValueError(f"{name}:{line}: {exc} {renderer.coordinates}") from exc
    for span in renderer.spans:
        span.setdefault("template", name)
    return SharedExpansion("".join(renderer.lines), name, sha256(data).hexdigest(),
                           parser.params, renderer.spans, shared)
