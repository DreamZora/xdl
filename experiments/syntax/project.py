"""Build named modules from explicit, complete source snapshots."""

from dataclasses import dataclass, field
import json
from types import MappingProxyType

from .design import Design, Signature
from .dump_ir import dump_signature, module_ir
from .frontend import body
from .ir import Token
from .parser import Parser
from .outputs import emit


@dataclass(frozen=True, eq=False)
class Source:
    file: str
    text: str
    name: str
    tokens: tuple[Token, ...]

    @classmethod
    def read(cls, file, text):
        p = Parser(text)
        try:
            p.need("module")
            name = p.name()
        except ValueError as exc:
            raise ValueError(f"{file}:{exc}") from None
        return cls(file, text, name, tuple(p.tokens))


@dataclass(eq=False)
class Definition:
    source: Source
    design: Design
    signature: Signature
    outputs: dict[tuple[str, bool, str, bool], str] = field(default_factory=dict)

    def rtl(self, symbol, simulation, target, comments):
        key = symbol, simulation, target, comments
        if key not in self.outputs:
            try:
                self.outputs[key] = emit(self.design, symbol=symbol, simulation=simulation,
                                         target=target, source=self.source.file, comments=comments)
            except ValueError as exc:
                raise ValueError(f"{self.source.file}:{exc} in {symbol}") from None
        return self.outputs[key]


class Build:
    """A successful snapshot. Child definitions precede their callers."""

    def __init__(self, top, order, rebuilt):
        self.top = top
        self._order = order
        self.definitions = MappingProxyType({n: e.signature for n, e in order.items()})
        self.rebuilt = tuple(n for n, entry in order.items() if entry in rebuilt)
        self.reused = tuple(n for n, entry in order.items() if entry not in rebuilt)

    def rtl(self, *, simulation=False, target="sv", comments=True):
        target = "sv" if target == "rtl" else target
        return "".join(entry.rtl(n, simulation, target, comments)
                       for n, entry in self._order.items())

    def ir(self):
        data = {
            "format": "xumi-project-v1", "top": self.top,
            "definitions": {n: module_ir(e.design, e.source.file) for n, e in self._order.items()},
        }
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"

    def signature(self):
        entry = self._order[self.top]
        return dump_signature(entry.signature, entry.source.file)


class Project:
    """Keep only reachable definitions of the last successful in-process build."""

    def __init__(self):
        self._files = {}
        self._entries = {}
        self._requests = {}

    def build_files(self, source, libraries, params=None):
        """Resolve the root by the declaration in its file, never by filename."""
        sources = {}
        for path in (source, *libraries):
            if str(path) in sources:
                raise ValueError(f"{path}: E_MODULE: duplicate source")
            sources[str(path)] = path.read_text(encoding="utf-8")
        return self.build(sources, None, params, top_file=str(source))

    def build(self, sources, top, params=None, *, top_file=None):
        files, index = {}, {}
        for path, text in sources.items():
            file = str(path)
            unit = self._files.get(file)
            if unit is None or unit.text != text:
                unit = Source.read(file, text)
            if unit.name in index:
                raise ValueError(f"{file}: E_MODULE: duplicate {unit.name}, "
                                 f"already defined in {index[unit.name].file}")
            files[file] = index[unit.name] = unit

        if top_file is not None:
            top = files[top_file].name

        # _entries is in dependency order. A new source object invalidates all
        # its specializations, then each of their callers, even for body edits.
        available = {}
        for symbol, entry in self._entries.items():
            if index.get(entry.source.name) is entry.source and all(
                inst.signature.symbol in available for inst in entry.design.instances.values()
            ):
                available[symbol] = entry
        requests = {key: sym for key, sym in self._requests.items() if sym in available}
        active, rebuilt = set(), set()

        def visit(name, overrides, path):
            if name in active:
                raise ValueError(f"E_CYCLE: recursive module {name} at {path}")
            if name not in index:
                raise ValueError(f"E_MODULE: unknown module {name} at {path}")
            unit = index[name]
            request = (name, tuple(sorted(overrides.items())))
            if request in requests:
                return available[requests[request]]

            active.add(name)
            p = Parser(None, tokens=unit.tokens, path=path)
            try:
                p.parameters(overrides)
                symbol = p.design.signature().symbol
                if symbol not in available:
                    p.interface()
                    design = yield from body(p)
                    entry = Definition(unit, design, design.signature())
                    available[symbol] = entry
                    rebuilt.add(entry)
                requests[request] = symbol
                return available[symbol]
            except ValueError as exc:
                raise ValueError(f"{unit.file}:{exc} in {path} {p.params}") from None
            finally:
                active.remove(name)

        params = {} if params is None else params
        if any(type(v) is not int for v in params.values()):
            raise ValueError(f"E_PARAM: expected integer parameters for {top}")
        # One suspended parser per active instance. Never recurse through
        # Python frames, including when a cached subtree is first reached.
        stack = [(top, top, visit(top, params, top))]
        sites = []
        answer = None
        while stack:
            name, path, frame = stack[-1]
            try:
                alias, child, args, at = frame.send(answer)
            except StopIteration as done:
                stack.pop()
                if not stack:
                    root = done.value
                    break
                sites.pop()
                answer = done.value.signature
            except ValueError as exc:
                raise ValueError("\n  ".join([str(exc), *reversed(sites)])) from None
            else:
                child_path = f"{path}.{alias}"
                site = f"{index[name].file}:{at.line}:{at.column}"
                sites.append(f"{site}: {child_path} -> {child} {args}")
                stack.append((child, child_path, visit(child, args, child_path)))
                answer = None

        # Reconstruct the same postorder after an edit, even when a caller
        # is reused wholesale. Omit specializations no longer reachable.
        entries = {}
        pending = [(root, False)]
        while pending:
            entry, ready = pending.pop()
            key = entry.signature.symbol
            if key in entries:
                continue
            if ready:
                entries[key] = entry
            else:
                pending.append((entry, True))
                pending.extend((available[inst.signature.symbol], False)
                               for inst in reversed(entry.design.instances.values()))

        # Publish atomically. A failed edit leaves the previous dependency graph intact.
        self._files, self._entries = files, entries
        self._requests = {key: sym for key, sym in requests.items() if sym in entries}
        order = {top if entry is root else sym: entry for sym, entry in entries.items()}
        return Build(top, order, rebuilt)
