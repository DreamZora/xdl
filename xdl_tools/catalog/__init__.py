"""Query explicitly bound XDL source libraries through the Rust compiler."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import tomllib

from ..ir import SIGNATURE_FORMATS
from ..project import ProjectError, digest
from ..project.manifest import library_flags, library_options, validate_library_key
from ..project.sources import source_graph

STANDARD = Path(__file__).resolve().parents[2] / "stdlib/catalog.toml"


def bindings(catalogs, libraries):
    """Read maps only. Rust follows the selected imports and checks identities."""
    entries = list(libraries)
    for filename in catalogs:
        with filename.open("rb") as stream:
            data = tomllib.load(stream)
        if set(data) != {"libraries"} or not isinstance(data["libraries"], dict):
            raise ProjectError("E_CATALOG", f"{filename}: expected only a [libraries] table")
        for key, raw in data["libraries"].items():
            validate_library_key(key)
            if not isinstance(raw, str) or Path(raw).is_absolute():
                raise ProjectError("E_LIBRARY", f"{filename}: quote the key and use a relative path for {key}")
            entries.append(f"{key}={filename.parent / raw}")
    mapping = library_options(entries)
    if not mapping:
        raise ProjectError("E_CATALOG", "select --std, --catalog FILE or --library KEY=FILE")
    return {key: Path(os.path.abspath(path)) for key, path in mapping.items()}


class Selection:
    """One compiler-verified selection. Keep the temporary importer for signature queries."""

    def __init__(self, compiler, probe, mapping, roots):
        self.compiler = compiler
        self.probe = probe
        self.graph = source_graph(compiler, probe.parent, probe.name, [], mapping)
        self.libraries = {row["key"]: mapping[row["key"]] for row in self.graph.bindings}
        self.groups = {}
        self.public = {}
        for key in roots:
            indices = [s for s in self.graph.values() if s.key == key and s.kind == "library"]
            if len(indices) != 1 or indices[0].path != mapping[key].resolve(strict=True):
                raise ProjectError("E_SOURCES", f"{key}: missing library index")
            index = indices[0]
            exports = {}
            for spelling, src in self.graph.items():
                if src.key != key or src.kind != "module" or not src.public:
                    continue
                if src.name in exports or src.library != index.name:
                    raise ProjectError("E_SOURCES", f"{key}: ambiguous public module {src.name}")
                self.public[f"{key}.{src.name}"] = spelling
                exports[src.name] = dict(source=spelling, sha256=src.sha256)
            if not exports:
                raise ProjectError("E_SOURCES", f"{key}: no public modules")
            self.groups[key] = dict(name=index.name, source=str(mapping[key]),
                                    sha256=index.sha256, exports=exports)

    def signature(self, member, params=(), images=(), *, notices=None):
        if member not in self.public:
            raise ProjectError("E_VISIBILITY", f"{member}: not a public export")
        path = self.public[member]
        # With just the member file Rust cannot resolve private siblings.
        # Supplying the same importer also retains the actual logical identity.
        cmd = [self.compiler, path, "--lib", self.probe, "--emit", "signature",
               *library_flags(self.libraries)]
        for flag, values in (("-P", params), ("--image", images)):
            for value in values:
                cmd.extend([flag, value])
        result = subprocess.run(cmd, capture_output=True, timeout=90)
        if result.returncode:
            raise ProjectError("E_SIGNATURE", f"{member}: {result.stderr.decode(errors='replace').strip()}")
        data = json.loads(result.stdout)
        key, name = member.rsplit(".", 1)
        if (not isinstance(data, dict) or data.get("format") not in SIGNATURE_FORMATS
                or data.get("source") != path or data.get("module") != key.replace(".", "$")+"$$"+name
                or any(not isinstance(data.get(n), dict) for n in ("inputs", "outputs", "domains", "parameters"))
                or not isinstance(data.get("constraints"), list)):
            raise ProjectError("E_SIGNATURE", f"{member}: inconsistent compiler signature")
        if notices is not None:
            for line in result.stderr.decode(errors="replace").splitlines():
                if re.fullmatch(r".+:[0-9]+:[0-9]+: NOTICE N_UNVERIFIED_PARAMS: .+", line):
                    notices.append(line)
        return dict(member=member, sha256=self.graph[path].sha256, signature=data)


@contextmanager
def select(compiler, mapping, keys):
    """Resolve a temporary root with only the requested imports. No source file is edited."""
    compiler = compiler.resolve(strict=True)
    if len(set(keys)) != len(keys):
        raise ProjectError("E_LIBRARY", "duplicate requested library")
    roots = sorted(keys or mapping)
    for key in roots:
        validate_library_key(key)
        if key not in mapping:
            raise ProjectError("E_LIBRARY", f"{key}: no binding supplied")
    with TemporaryDirectory(prefix="xdl-catalog-") as directory:
        probe = Path(directory)/"Probe.xdl"
        # Keys were validated by library_options. Always use an alias so that a
        # reserved final segment and coincident short names are both legal.
        imports = "".join(f"import {key} as Lib{i}\n" for i, key in enumerate(roots))
        probe.write_text(imports+"module CatalogProbe(in unused:bit) {}\n", encoding="utf-8")
        selection = Selection(compiler, probe, mapping, roots)
        yield selection
        for src in selection.graph.values():
            if digest(src.path) != src.sha256:
                raise ProjectError("E_CHANGED", f"{src.path}: changed during catalog query")
