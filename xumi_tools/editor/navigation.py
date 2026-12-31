"""Resolve module types and file-local imports in a checked, live Xumi source group."""
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from ..ir import hierarchy
from . import constants
from .diagnostics import Workspace
from .syntax import _tokens, header, indices, instance_type
from .text import line_range, offset


@dataclass(frozen=True, order=True)
class Site:
    path: Path
    row: int
    column: int
    name: str

    def span(self, lines):
        return line_range(self.row, lines[self.path][self.row], self.column, self.column + len(self.name))


def _end(tokens, start):
    """Return the token after a local port or an indexed child port."""
    _, j = indices(tokens, start + 1)
    if j < len(tokens) and tokens[j].name == ".":
        return j + 2, tokens[start]
    return j, None


def _connections(tokens):
    # 'connect' remains a legal identifier. Require a whole left endpoint
    # followed by the arrow, not e.g. a function argument named connect.
    for i, site in enumerate(tokens):
        if site.name != "connect" or i+1 == len(tokens) or not tokens[i+1].name.isidentifier():
            continue
        arrow, left = _end(tokens, i+1)
        if arrow >= len(tokens) or tokens[arrow].name != "->":
            continue
        end, right = _end(tokens, arrow+1)
        yield (left, tokens[arrow-1]), (right, tokens[end-1])


def type_arguments(tokens, start):
    """Bare identifiers in an instance parameter list; skip nested calls and widths."""
    if tokens[start].name != "[":
        return
    depth = 1
    for i in range(start + 1, len(tokens)):
        name = tokens[i].name
        if name in ("(", "["):
            depth += 1
        elif name in (")", "]"):
            depth -= 1
            if not depth:
                return
        elif depth == 1 and name == "=" and tokens[i+2].name in ("]", ","):
            yield tokens[i-1], tokens[i+1]


class Index:
    """Token positions supply ranges. Rust supplies declaring files and actual call edges."""

    def __init__(self, server, path, docs):
        self.workspace = workspace = Workspace(server.project, docs, server.libraries)
        self.lines = {}
        self.tokens = {}
        self.files = {}
        self.roles = {}
        self.targets = {}
        self.type_keys = {}
        self.type_args = set()
        self.instances = defaultdict(set)
        self.connections = defaultdict(set)
        self.arrays = defaultdict(set)
        self.edges = {}
        self.bindings = {}
        self.members = {path}
        self.roots = set()
        groups = workspace.groups()
        # Include every open caller sharing an input. Ignore unrelated broken files.
        while more := {r for r, files in groups.items() if r not in self.roots and files & self.members}:
            self.roots.update(more)
            for r in more:
                self.members.update(groups[r])
        for root in sorted(self.roots):
            if root in workspace.images or root.suffix != ".xum" or workspace.headers[root].kind == "library":
                raise ValueError("open an importing module or select its project")
            data = {}
            issue = workspace.check(server.session, root, groups[root], navigation=data)
            if issue:
                source, diagnostic, _ = issue
                raise ValueError(f"{source}: {diagnostic['code']}: {diagnostic['message']}")
            try:
                self._read(root, groups[root], data["sources"], data["ir"])
            except (AttributeError, KeyError, TypeError, IndexError, ValueError) as exc:
                # Ownership and location checks need the live index. A broken
                # artifact here must retire the child just like a bad V1 frame.
                server.session.close(abort=True)
                raise ValueError(f"{root}: E_EDITOR_CHECK: {exc}") from exc
        self._exports()
        # Parse only checked module bodies, not unused library members.
        modules = [s for s, role in self.roles.items() if role == "module"]
        members = {}
        for module in modules:
            tokens = self.tokens[module.path]
            text = workspace.text(module.path)
            for site, declaration, role in constants.bindings(text, tokens, tokens.index(module),
                                                             self.type_args, self.arrays[module.path]):
                self._unique(self.targets, site, declaration)
                if site == declaration:
                    self.roles[declaration] = role
                    if role in ("type_param", "endpoint"):
                        members[module.path, role, site.name] = site
        # A call-site key belongs to the callee, its value to the caller.
        for site, child in self.type_keys.items():
            self.targets[site] = members[child, "type_param", site.name]
        for path, links in self.connections.items():
            for instance, port in links:
                owner = path
                if instance:
                    choices = self.instances[path, instance.name]
                    if len(choices) != 1:
                        continue  # unchecked or non-unique generated declarations
                    (declaration, owner), = choices
                    self._unique(self.targets, instance, declaration)
                    self._unique(self.targets, declaration, declaration)
                    self.roles[declaration] = "instance"
                if target := members.get((owner, "endpoint", port.name)):
                    self._unique(self.targets, port, target)

    @staticmethod
    def _unique(table, key, value):
        if table.setdefault(key, value) != value:
            raise ValueError(f"ambiguous ownership at {key}")

    def _read(self, root, group, sources, ir):
        if sources["format"] != "xumi-sources-v1":
            raise ValueError("expected Xumi source inventory v1")
        paths = set()
        for row in sources["files"]:
            path = Path(row["path"]).resolve()
            if path not in group or path in paths:
                raise ValueError(f"unexpected source: {path}")
            paths.add(path)
            self._unique(self.files, path, row)
            if path not in self.lines:
                text = self.workspace.text(path)
                if sha256(text.encode()).hexdigest() != row["sha256"]:
                    raise ValueError(f"source changed: {path}")
                self.lines[path] = text.split("\n")
                self.tokens[path] = [Site(path, r, c, word) for word, r, c in _tokens(self.lines[path])]
        if paths != {p for p in group - self.workspace.images if p.suffix == ".xum"}:
            raise ValueError("editor and compiler source sets differ")

        logical = {}
        for b in sources.get("bindings", ()):
            path, dest = Path(b["source"]).resolve(), Path(b["path"]).resolve()
            self._unique(logical, (path, b["key"]), b["local"])
            self.bindings[root, path, b["key"]] = dest

        top, definitions = hierarchy(ir)
        # Follow instance names from the root instead of sorting specialization
        # symbols. A local payload rename changes symbols, not the call graph.
        order = [top]
        keys = {top: 0}
        for symbol in order:
            unit = definitions[symbol]
            path = Path(unit["source"]).resolve()
            tokens = self.tokens[path]
            by_point = {(s.row, s.column): i for i, s in enumerate(tokens)}

            def locate(at, word, keyword):
                i = by_point[at["line"] - 1, at["column"] - 1]
                if (not i or tokens[i - 1].name != keyword or tokens[i].name != word
                        or at["end_column"] - at["column"] != len(word)):
                    raise ValueError(f"unexpected {keyword} location in {path}")
                return i

            def module(u):
                p = Path(u["source"]).resolve()
                return Site(p, u["at"]["line"]-1, u["at"]["column"]-1, self.files[p]["name"])

            declaration = module(unit)
            locate(unit["at"], declaration.name, "module")
            self.roles[declaration] = "module"
            self._unique(self.targets, declaration, declaration)
            for name, signal in unit["signals"].items():
                if "shape" not in signal.get("layout", {}) or not name.isidentifier():
                    continue
                at = signal["at"]
                site = tokens[by_point[at["line"] - 1, at["column"] - 1]]
                if site.name == name:
                    self.arrays[path].add(site)
            # Even a one-direction interface has a ref on its sending side.
            # Never jump from an inactive branch to a live, same-named instance.
            links = list(_connections(tokens))
            if links:
                reads = {(n["at"]["line"]-1, n["at"]["column"]-1)
                         for n in unit["nodes"] if n["op"] == "ref"}
                for pair in links:
                    if any((p.row, p.column) in reads for _, p in pair):
                        self.connections[path].update(pair)
            aliases = {}
            for ref in header(self.workspace.text(path)).references:
                name, line, column = ref.local
                i = by_point[line, column]
                site = tokens[i]
                if ref.logical and logical[path, ref.target] != name:
                    raise ValueError(f"unexpected local import at {site}")
                aliases[name] = site
                self.roles[site] = "alias" if ref.logical and tokens[i-1].name == "as" else "import"
                self._unique(self.targets, site, site)

            params = tuple(sorted(unit["parameters"].items()))
            for instance, edge in sorted(unit.get("instances", {}).items()):
                if edge["definition"] not in keys:
                    keys[edge["definition"]] = len(order)
                    order.append(edge["definition"])
                base, generated, suffix = instance.partition("$gen$")
                indices = suffix.split("$") if generated else []
                i = locate(edge["at"], base, "inst")
                rank, qualifier, callee = instance_type(tokens, i)
                if rank != len(indices) or not all(idx.isascii() and idx.isdigit() for idx in indices):
                    raise ValueError("instance indices differ from compiler binding")
                child = definitions[edge["definition"]]
                target = module(child)
                if qualifier:
                    self._unique(self.targets, qualifier, aliases[qualifier.name])
                if callee.name != target.name:
                    raise ValueError("module spelling differs from compiler binding")
                self._unique(self.targets, callee, target)
                if links:
                    self.instances[path, base].add((tokens[i], target.path))
                if "type_parameters" in child:
                    start = by_point[callee.row, callee.column] + 1
                    for key, value in type_arguments(tokens, start):
                        if key.name in child["type_parameters"]:
                            self._unique(self.type_keys, key, target.path)
                            self.type_args.add(value)
                # Preserve the instance identity across specialization names changing.
                key = (root, path, params, keys[symbol], instance)
                value = (target.path, child["parameters"], keys[edge["definition"]], edge["inputs"], edge["outputs"],
                         edge["controls"], edge["domain"])
                self._unique(self.edges, key, value)
        if len(keys) != len(definitions):
            raise ValueError("unreachable module in checked project")

    def _exports(self):
        declared = {s.path: s for s, role in self.roles.items() if role == "module"}
        for path, row in self.files.items():
            if row["kind"] != "library":
                continue
            tokens = self.tokens[path]
            for i, token in enumerate(tokens):
                # Check the declaration's path too. Two logical libraries may
                # share both a library name and an exported name.
                if token.name != "from":
                    continue
                member = (path.parent / tokens[i+1].name[1:-1]).resolve()
                if member not in declared:
                    continue
                target = declared[member]
                source = self.files[member]
                if (tokens[i-1].name != target.name or source["library"] != row["name"]
                        or source.get("key") != row.get("key")
                        or source["public"] != (tokens[i-2].name == "export")):
                    raise ValueError("library declaration does not match compiler sources")
                self._unique(self.targets, tokens[i-1], target)

    def find(self, path, point):
        text = self.workspace.text(path)
        cursor = offset(text, point)
        column = cursor - text.rfind("\n", 0, cursor) - 1
        for site, target in self.targets.items():
            if site.path == path and site.row == point["line"] and site.column <= column < site.column+len(site.name):
                return site, target
        return None, None

    def uses(self, target):
        return sorted(s for s, t in self.targets.items() if t == target)


def navigate(server, method, path, params):
    index = Index(server, path, server.docs)
    _, target = index.find(path, params["position"])

    def location(s):
        return {"uri": server.uri(s.path), "range": s.span(index.lines)}

    if method == "textDocument/definition":
        return location(target) if target else None
    include = params["context"]["includeDeclaration"]
    if type(include) is not bool:
        raise ValueError("expected boolean includeDeclaration")
    return [location(s) for s in index.uses(target) if include or s != target]
