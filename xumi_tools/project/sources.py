"""Use the compiler's import graph. Never synthesize --lib flags for its members."""

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re
import subprocess

from ..ir import PROJECT_FORMATS
from .manifest import ProjectError, digest, library_flags, validate_library_key
from .scopes import library_bindings, validate_sources


def images_match(ir, mapped, declared):
    """Netmaps contain the exact elaborated read set, project locks all bindings."""
    units = ir["definitions"].values() if ir["format"] in PROJECT_FORMATS else (ir,)
    used = {bank["image"] for unit in units for bank in unit.get("memories", {}).values()
            if bank.get("image")}
    return used <= declared.keys() and mapped == {name: declared[name] for name in used}


@dataclass(frozen=True)
class Source:
    path: Path
    kind: str
    library: str | None
    name: str
    public: bool
    sha256: str
    key: str | None = None

    def metadata(self):
        record = dict(kind=self.kind, library=self.library, name=self.name, public=self.public)
        if self.key is not None:
            record["key"] = self.key
        return record


class SourceGraph(dict[str, Source]):
    """Files by compiler spelling plus the actual logical imports in this graph."""

    def __init__(self, files, bindings=()):
        super().__init__(files)
        self.bindings = tuple(bindings)


def _checked_bindings(rows, files, directory, libraries, roots):
    if not isinstance(rows, list):
        raise ValueError("expected a bindings array")
    seen, names = set(), {}
    selected = {key: (directory / file).resolve() for key, file in libraries.items()}
    for row in rows:
        key, caller, path = row["key"], row["source"], row["path"]
        if key not in selected and roots:
            # Validate the compiler's actual choice. Never scan roots for keys.
            validate_library_key(key)
            suffix = Path(*key.split(".")).with_suffix(".xum")
            candidates = {(directory / root / suffix).resolve() for root in roots
                          if (directory / root / suffix).is_file()}
            if candidates != {files[path].path}:
                raise ValueError(f"{key}: inconsistent root selection {path}")
            selected[key] = files[path].path
        if (key not in selected or files[caller].kind != "module"
                or files[path].kind != "library" or files[path].key != key
                or row["library"] != files[path].name
                or files[path].path != selected[key]
                or not isinstance(row["local"], str) or not row["local"]
                or any(type(row[k]) is not int or row[k] < 1 for k in ("line", "column"))
                or (caller, key) in seen):
            raise ValueError(f"inconsistent binding for {caller}: {key} -> {path}")
        seen.add((caller, key))
        names[key] = row["library"]
    for src in files.values():
        if src.key is not None and (src.key not in names or names[src.key] != src.library):
            raise ValueError(f"unbound source: {src.path}")
    return rows


def has_import(path):
    """Only gate the new CLI mode. Rust owns the grammar and path resolution."""
    with path.open(encoding="utf-8", errors="replace", newline="\n") as stream:
        for line in stream:
            head = line.partition("//")[0].lstrip()
            if head:
                return re.match(r"import(?![a-zA-Z_0-9])", head) is not None
    return False


def source_graph(compiler, directory, top, libs, libraries=None, *, roots=(),
                 selection=None, expose=True):
    """Return all records by compiler spelling, or {} for non-importing designs."""
    explicit = [directory / p for p in [top, *libs]]
    if not selection and not any(has_import(p) for p in explicit):
        return SourceGraph({})
    libraries = dict(libraries or {})
    if selection and expose:
        # Make declared dependencies resolvable while the compiler reads
        # headers. Check the exact caller of each edge before accepting any.
        for key, path in library_bindings(selection).items():
            if key in libraries and (directory / libraries[key]).resolve() != path:
                raise ProjectError("E_LIBRARY", f"conflicting extension library {key}")
            libraries[key] = Path(os.path.relpath(path, directory)).as_posix()
    emit = "source-graph" if selection else "sources"
    command = [compiler, top, "--emit", emit, *library_flags(libraries)]
    for root in roots:
        command.extend(["--library-root", root])
    for path in libs:
        command.extend(["--lib", path])
    result = subprocess.run(command, capture_output=True, cwd=directory, timeout=90)
    if result.returncode:
        message = result.stderr.decode(errors="replace").strip()
        code = re.search(r"\bE_[A-Z0-9_]+\b", message)
        raise ProjectError(code.group() if code else "E_SOURCES",
                           f"{top}: --emit {emit} failed: {message}")
    try:
        graph = json.loads(result.stdout)
        if selection:
            validate_sources(selection, graph, directory, expose=expose)
        elif graph["format"] != "xumi-sources-v1" or not isinstance(graph["files"], list):
            raise ValueError("expected xumi-sources-v1")
        files, actual = {}, set()
        for row in graph["files"]:
            key = row["path"]
            path = (directory / key).resolve(strict=True)
            src = Source(path, row["kind"], row["library"], row["name"], row["public"],
                         row["sha256"], row.get("key"))
            if (path in actual or not path.is_file() or src.kind not in ("module", "library")
                    or not isinstance(src.name, str) or type(src.public) is not bool
                    or not (src.library is None or isinstance(src.library, str))):
                raise ValueError(f"duplicate or invalid source: {key}")
            if digest(path) != src.sha256:
                raise ProjectError("E_CHANGED", f"{key}: SHA-256 differs from --emit sources")
            files[key] = src
            actual.add(path)
        if not {p.resolve() for p in explicit} <= actual or not (selection or any(
                src.kind == "library" for src in files.values())):
            raise ValueError("missing explicit source or library index")
        bindings = _checked_bindings(graph.get("bindings", []), files, directory, libraries, roots)
        return SourceGraph(files, bindings)
    except (TypeError, KeyError, ValueError) as error:
        if isinstance(error, ProjectError):
            raise
        raise ProjectError("E_SOURCES", f"{top}: invalid --emit {emit}: {error}") from error


def discover(project, compiler):
    """Attach each unit's own imports, without claiming ownership of shared libraries."""
    units = project.units()
    owners = {p: unit.name for unit in units.values() for p in (unit.source, *unit.local_libs)}
    # Check before copying. A hard link turns into an independent file in the
    # isolated build tree, losing the alias that matters for package ownership.
    def identity(path):
        info = path.stat()
        return info.st_dev, info.st_ino

    declared = {identity(p): name for p, name in owners.items()}
    known, resolved = {}, {}
    selections = {}
    for name, unit in units.items():
        # Do not let a missing import quietly bind against a sibling's table
        # when all package sources are later passed to the root compiler.
        graph = source_graph(compiler, unit.manifest.parent, unit.relative(unit.source),
                             [unit.relative(p) for p in unit.local_libs], unit.library_paths(local=True),
                             roots=[unit.relative(p) for p in unit.library_roots],
                             selection=project.extensions, expose=unit is project)
        # The package-specific discovery phase produces exact identities for
        # linking, including transitive imports. Never merge search roots.
        libraries = dict(unit.local_libraries)
        for row in graph.bindings:
            libraries[row["key"]] = graph[row["path"]].path
        for key, index in libraries.items():
            other, original = selections.setdefault(key, (name, index))
            if original != index:
                raise ProjectError("E_LIBRARY", f"conflicting library {key}: {other} selects "
                                   f"{original}, {name} selects {index}", key=key)
        imports = []
        for src in graph.values():
            key = identity(src.path)
            if key in declared:
                if owners.get(src.path) != name or src.library is not None or src.kind != "module":
                    raise ProjectError("E_VISIBILITY", f"{name} cannot import a manifest module: "
                                       f"{src.path}", provider=declared[key])
                continue
            first = known.setdefault(key, src)
            if first.key != src.key:
                raise ProjectError("E_LIBRARY", f"{src.path}: conflicting library keys "
                                   f"{first.key!r} and {src.key!r}")
            if not src.library or first != src:
                raise ProjectError("E_VISIBILITY", f"{src.path}: conflicting library declarations")
            imports.append(src)
        resolved[name] = replace(unit, local_imports=tuple(imports), bindings=graph.bindings,
                                 local_libraries=libraries,
                                 dependencies={dep: resolved[dep] for dep in unit.dependencies})
    return resolved[project.name]
