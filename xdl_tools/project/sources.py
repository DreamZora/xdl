"""Use the compiler's import graph. Never synthesize --lib flags for its members."""

from dataclasses import dataclass, replace
import json
from pathlib import Path
import re
import subprocess

from .manifest import ProjectError, digest


@dataclass(frozen=True)
class Source:
    path: Path
    kind: str
    library: str | None
    name: str
    public: bool
    sha256: str

    def metadata(self):
        return dict(kind=self.kind, library=self.library, name=self.name, public=self.public)


def has_import(path):
    """Only gate the new CLI mode. Rust owns the grammar and path resolution."""
    with path.open(encoding="utf-8", errors="replace", newline="\n") as stream:
        for line in stream:
            head = line.partition("//")[0].lstrip()
            if head:
                return re.match(r"import(?![a-zA-Z_0-9])", head) is not None
    return False


def source_graph(compiler, directory, top, libs):
    """Return all records by compiler spelling, or {} for non-importing designs."""
    explicit = [directory / p for p in [top, *libs]]
    if not any(has_import(p) for p in explicit):
        return {}
    command = [compiler, top, "--emit", "sources"]
    for path in libs:
        command.extend(["--lib", path])
    result = subprocess.run(command, capture_output=True, cwd=directory, timeout=90)
    if result.returncode:
        message = result.stderr.decode(errors="replace").strip()
        code = re.search(r"\bE_[A-Z0-9_]+\b", message)
        raise ProjectError(code.group() if code else "E_SOURCES",
                           f"{top}: --emit sources failed: {message}")
    try:
        graph = json.loads(result.stdout)
        if graph["format"] != "xdl-sources-v1" or not isinstance(graph["files"], list):
            raise ValueError("expected xdl-sources-v1")
        files, actual = {}, set()
        for row in graph["files"]:
            key = row["path"]
            path = (directory / key).resolve(strict=True)
            src = Source(path, row["kind"], row["library"], row["name"], row["public"], row["sha256"])
            if (path in actual or not path.is_file() or src.kind not in ("module", "library")
                    or not isinstance(src.name, str) or type(src.public) is not bool
                    or not (src.library is None or isinstance(src.library, str))):
                raise ValueError(f"duplicate or invalid source: {key}")
            if digest(path) != src.sha256:
                raise ProjectError("E_CHANGED", f"{key}: SHA-256 differs from --emit sources")
            files[key] = src
            actual.add(path)
        if not {p.resolve() for p in explicit} <= actual or not any(
                src.kind == "library" for src in files.values()):
            raise ValueError("missing explicit source or library index")
        return files
    except (TypeError, KeyError, ValueError) as error:
        if isinstance(error, ProjectError):
            raise
        raise ProjectError("E_SOURCES", f"{top}: invalid --emit sources: {error}") from error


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
    for name, unit in units.items():
        graph = source_graph(compiler, unit.manifest.parent, unit.relative(unit.source),
                             [unit.relative(p) for p in unit.local_libs])
        imports = []
        for src in graph.values():
            key = identity(src.path)
            if key in declared:
                if owners.get(src.path) != name or src.library is not None or src.kind != "module":
                    raise ProjectError("E_VISIBILITY", f"{name} cannot import a manifest module: "
                                       f"{src.path}", provider=declared[key])
                continue
            if not src.library or known.setdefault(key, src) != src:
                raise ProjectError("E_VISIBILITY", f"{src.path}: conflicting library declarations")
            imports.append(src)
        resolved[name] = replace(unit, local_imports=tuple(imports),
                                 dependencies={dep: resolved[dep] for dep in unit.dependencies})
    return resolved[project.name]
