"""Read explicit local dependencies. Nothing in a manifest is executable."""

from dataclasses import dataclass, field
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..extensions import Selection
    from .sources import Source


class ProjectError(ValueError):
    def __init__(self, code, message, **context):
        super().__init__(message)
        self.code = code
        self.context = context


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def digest(path):
    hasher = sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(262144):
            hasher.update(chunk)
    return hasher.hexdigest()


def _difference(expected, actual):
    """Locate the changed input in a stale lock; never trust stored hashes."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(expected.keys() | actual.keys()):
            if key not in expected or key not in actual:
                return [key]
            if actual[key] != expected[key]:
                return [key, *_difference(expected[key], actual[key])]
    return []


def validate_library_key(key):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)*", key):
        raise ProjectError("E_LIBRARY", f"expected dotted ASCII identifiers, got {key!r}")


def library_options(values):
    """Parse repeated --library arguments without silently shadowing a binding."""
    result = {}
    for pair in values:
        key, sep, value = pair.partition("=")
        validate_library_key(key)
        if (not sep or key in result or Path(value).suffix != ".xum"
                or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in value)):
            raise ProjectError("E_LIBRARY", f"invalid or duplicate --library {pair!r}")
        result[key] = value
    return result


def library_flags(libraries):
    return [item for key, path in sorted(libraries.items())
            for item in ("--library", f"{key}={path}")]


def _visit_unit(unit, ordered):
    # A recursive local function would retain each traversal until cyclic GC.
    if unit.name not in ordered:
        for dep in unit.dependencies.values():
            _visit_unit(dep, ordered)
        ordered[unit.name] = unit


@dataclass(frozen=True)
class Project:
    manifest: Path
    name: str
    version: str | None
    top: str
    source: Path
    local_libs: tuple[Path, ...]
    timing: tuple[Path, ...]
    params: dict[str, int]
    tests: dict[str, Path]
    dependencies: dict[str, "Project"]
    target: dict | None
    target_files: tuple[Path, ...]
    local_imports: tuple["Source", ...] = ()
    local_libraries: dict[str, Path] = field(default_factory=dict)
    bindings: tuple[dict, ...] = ()
    local_images: dict[str, Path] = field(default_factory=dict)
    library_roots: tuple[Path, ...] = ()
    extensions: "Selection | None" = None
    extension_args: tuple[Path, ...] = ()

    @property
    def images(self):
        """Each build sees exactly the image bindings in its dependency closure."""
        return {key: path for unit in self.units().values()
                for key, path in unit.local_images.items()}

    def image_paths(self):
        return {key: self.relative(path) for key, path in sorted(self.images.items())}

    @property
    def libraries(self):
        """Union for linking. Declaration conflicts were checked by resolve."""
        return {key: path for unit in self.units().values()
                for key, path in unit.local_libraries.items()}

    def library_paths(self, *, local=False):
        paths = self.local_libraries if local else self.libraries
        return {key: self.relative(path) for key, path in sorted(paths.items())}

    @property
    def imports(self):
        return tuple(sorted({src.path for unit in self.units().values()
                             for src in unit.local_imports}, key=self.relative))

    def units(self):
        """Postorder, sharing a diamond's common dependency."""
        ordered = {}
        _visit_unit(self, ordered)
        return ordered

    def relative(self, path):
        return Path(os.path.relpath(path, self.manifest.parent)).as_posix()

    @property
    def libs(self):
        return tuple(sorted((path for unit in self.units().values()
                             for path in (unit.source, *unit.local_libs)
                             if path != self.source), key=self.relative))

    def non_images(self, *, compiler_only=False):
        # A plain Xumi build consumes exported indices and imported members.
        # Other extension inputs still belong in the full snapshot and lock.
        extra = self.extensions.files if self.extensions and not compiler_only else ()
        return (self.manifest, self.source, *self.local_libs, *self.timing, *self.tests.values(),
                *self.target_files, *self.local_libraries.values(), *(s.path for s in self.local_imports),
                *extra)

    def files(self, *, compiler_only=False):
        return tuple(dict.fromkeys((*self.non_images(compiler_only=compiler_only), *self.local_images.values())))

    def records(self, *, compiler_only=False):
        """All declared inputs, relative to this root, including private files."""
        from .sources import has_import

        records = {}
        for name, unit in self.units().items():
            inputs = unit.files(compiler_only=compiler_only)
            record = dict(version=unit.version, top=unit.top, path=self.relative(unit.manifest),
                          dependencies=sorted(unit.dependencies),
                          sha256={self.relative(p): digest(p) for p in inputs})
            if unit.extensions and not compiler_only:
                for package in unit.extensions.closure.values():
                    for path, expected in package.hashes.items():
                        if record["sha256"][self.relative(path)] != expected:
                            raise ProjectError("E_CHANGED", f"{path}: extension changed during resolution")
                record["extensions"] = unit.extensions.lock()
            if unit.library_roots:
                record["library_roots"] = sorted(self.relative(p) for p in unit.library_roots)
            if unit.local_images:
                record["images"] = {
                    key: dict(path=self.relative(path), sha256=record["sha256"][self.relative(path)])
                    for key, path in unit.local_images.items()
                }
            if unit.local_libraries:
                used = {row["key"] for row in unit.bindings}
                record["libraries"] = {
                    key: dict(path=self.relative(path), sha256=record["sha256"][self.relative(path)],
                              used=key in used)
                    for key, path in unit.local_libraries.items()
                }
            if unit.bindings:
                record["bindings"] = [
                    dict(row, path=self.relative(unit.manifest.parent / row["path"]),
                         source=self.relative(unit.manifest.parent / row["source"]))
                    for row in unit.bindings
                ]
            if unit.local_imports:
                record["imports"] = {self.relative(src.path): src.metadata() for src in unit.local_imports}
            elif any(has_import(p) for p in (unit.source, *unit.local_libs)):
                raise ProjectError("E_SOURCES", f"{name}: resolve imports with compiler=... or --compiler")
            records[name] = record
        return records

    def lock(self):
        # Caller sources, tests and parameters are editable without repinning.
        packages = self.records()
        root = packages.pop(self.name)
        result = dict(format="xumi-lock-v1", dependencies=sorted(self.dependencies),
                      packages=packages, target=self.target)
        if "images" in root:
            result["images"] = root["images"]
        if "libraries" in root:
            result["libraries"] = root["libraries"]
        if "library_roots" in root:
            result["library_roots"] = root["library_roots"]
        if "extensions" in root:
            result["extensions"] = root["extensions"]
        if "imports" in root:
            result["imports"] = {p: dict(meta, sha256=root["sha256"][p])
                                 for p, meta in root["imports"].items()}
        return result

    @property
    def lockfile(self):
        return self.manifest.with_suffix(".lock")

    def verify_lock(self):
        try:
            actual = self.lockfile.read_bytes()
        except OSError as error:
            raise ProjectError("E_LOCK", f"{self.lockfile}: {error}") from error
        lock = self.lock()
        expected = encoded(lock)
        if actual != expected:
            try:
                changed = _difference(lock, json.loads(actual))
            except (ValueError, RecursionError):
                changed = []
            where = " / ".join(changed) if changed else "invalid lock encoding"
            raise ProjectError("E_LOCK", f"{self.lockfile}: stale or invalid dependency lock ({where})",
                               changed=changed, expected=sha256(expected).hexdigest(),
                               actual=sha256(actual).hexdigest())


def _table(data, key, path):
    value = data.get(key, {})
    if not isinstance(value, dict) or not all(value):
        raise ProjectError("E_MANIFEST", f"{path}: expected [{key}] with nonempty keys")
    return value


def _package(name, version, path):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name):
        raise ProjectError("E_PACKAGE", f"{path}: invalid package name {name!r}")
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ProjectError("E_PACKAGE", f"{path}: expected exact version x.y.z, got {version!r}")


def _check_images(project):
    """Reject aliases before the isolated snapshot can separate hard links."""
    if not project.images:
        return

    def identity(path):
        info = path.stat()
        return info.st_dev, info.st_ino

    units = project.units().values()
    occupied = {identity(path): path for unit in units for path in unit.non_images()}
    names, files = {}, {}
    for unit in units:
        for key, path in unit.local_images.items():
            previous = names.setdefault(key, path)
            if previous != path:
                raise ProjectError("E_IMAGE", f"{key} selects both {previous} and {path}")
            file = identity(path)
            if file in occupied:
                raise ProjectError("E_IMAGE", f"{key}: {path} aliases input {occupied[file]}")
            other = files.setdefault(file, key)
            if other != key:
                raise ProjectError("E_IMAGE", f"{path} bound as both {key} and {other}")


def _directory(manifest, raw):
    if (not isinstance(raw, str) or not raw or Path(raw).is_absolute()
            or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in raw)):
        raise ProjectError("E_INPUT", f"{manifest}: expected a relative directory, got {raw!r}")
    # Mirror Rust's lexical source_path before touching the filesystem.
    # A cancelled component must not redirect ".." or enter the snapshot.
    directory = (manifest.parent / os.path.normpath(raw)).resolve(strict=True)
    if not directory.is_dir():
        raise ProjectError("E_INPUT", f"{manifest}: not a directory: {raw}")
    return directory


def _extensions(manifest, entries, command_line):
    from ..extensions import resolve as select

    aliases = {}
    if isinstance(entries, dict):
        paths = [_directory(manifest, path) for path in entries.values()]
        aliases = dict(zip(paths, entries))
    elif isinstance(entries, list):
        paths = [_directory(manifest, path) for path in entries]
    else:
        raise ProjectError("E_EXTENSION", f"{manifest}: expected extension directories or aliases")
    try:
        return select([*paths, *command_line], base=manifest.parent, aliases=aliases)
    except (OSError, ValueError) as error:
        raise ProjectError("E_EXTENSION", f"{manifest}: {error}") from error


def resolve(path: str | Path, *, compiler=None, extensions=()) -> Project:
    """Read a project without building it or enforcing its lock (suitable for editors)."""
    import tomllib

    loaded, owners, names, indices = {}, {}, {}, {}

    def load(path, chain):
        if path in chain:
            raise ProjectError("E_CYCLE", "package cycle: " + " -> ".join(map(str, (*chain, path))))
        if path in loaded:
            return loaded[path]
        if not path.is_file():
            raise ProjectError("E_INPUT", f"{path}: expected a manifest file")
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except ValueError as error:
            raise ProjectError("E_MANIFEST", f"{path}: {error}") from error
        fields = {"version", "top", "source", "libs", "params", "tests", "timing",
                  "dependencies", "package", "target", "libraries", "images", "library_roots", "extensions"}
        extra = data.keys() - fields
        if extra:
            raise ProjectError("E_MANIFEST", f"{path}: unknown fields {sorted(extra)}")
        if type(data.get("version")) is not int or data["version"] != 1:
            raise ProjectError("E_MANIFEST", f"{path}: expected version = 1")

        name, version = "@root", None
        if chain or "package" in data:
            package = _table(data, "package", path)
            if set(package) != {"name", "version"}:
                raise ProjectError("E_PACKAGE", f"{path}: expected [package] name and version")
            name, version = package["name"], package["version"]
            _package(name, version, path)
        if name in names:
            raise ProjectError("E_PACKAGE", f"duplicate package {name}: {names[name]} and {path}")
        names[name] = path

        def select(raw, suffix, *, shared=False):
            if (not isinstance(raw, str) or Path(raw).is_absolute()
                    or Path(raw).suffix != suffix or "\0" in raw):
                raise ProjectError("E_INPUT", f"{path}: expected relative {suffix} path, got {raw!r}")
            file = (path.parent / raw).resolve(strict=True)
            if not file.is_file():
                raise ProjectError("E_INPUT", f"{path}: not a file: {raw}")
            if suffix != ".toml" and not shared:
                if file in owners:
                    raise ProjectError("E_DUPLICATE", f"duplicate file {file}: {owners[file]} and {path}")
                owners[file] = path
            return file

        def paths(key, suffix):
            raw = data.get(key, [])
            if not isinstance(raw, list):
                raise ProjectError("E_MANIFEST", f"{path}: expected an array of {key}")
            return tuple(sorted(select(item, suffix) for item in raw))

        top = data.get("top")
        if not isinstance(top, str) or not top.isidentifier():
            raise ProjectError("E_MANIFEST", f"{path}: expected top module name")
        params = _table(data, "params", path)
        for key, value in params.items():
            if not key.isidentifier() or type(value) is not int or value < 0:
                raise ProjectError("E_MANIFEST", f"{path}: invalid natural parameter {key}={value!r}")
        tests = {key: select(raw, ".jsonl")
                 for key, raw in sorted(_table(data, "tests", path).items())}
        source = select(data.get("source"), ".xum")
        libs = paths("libs", ".xum")
        timing = paths("timing", ".xumt")
        target, target_files = None, ()
        if "target" in data:
            if chain:
                raise ProjectError("E_TARGET", f"{path}: only the root selects a target")
            from .targets import resolve as target_resolver
            selection = target_resolver(path, data)
            target = selection.lock()
            for pkg in selection.packages.values():
                target_files += (pkg.path, *pkg.files.values())
                libs += tuple(select(os.path.relpath(p, path.parent), ".xum") for p in pkg.libs)

        roots = data.get("library_roots", [])
        if not isinstance(roots, list):
            raise ProjectError("E_MANIFEST", f"{path}: expected an array of library_roots")
        library_roots = tuple(sorted({_directory(path, item) for item in roots}))
        if chain and "extensions" in data:
            raise ProjectError("E_EXTENSION", f"{path}: only the root selects extensions")
        args = () if chain else tuple(Path(os.path.normpath(p)).resolve() for p in extensions)
        selected = None
        if args or "extensions" in data:
            selected = _extensions(path, data.get("extensions", []), args)
        libraries = dict(selected.libraries) if selected else {}
        for key, value in sorted(_table(data, "libraries", path).items()):
            validate_library_key(key)
            if not isinstance(value, str):
                raise ProjectError("E_LIBRARY", f'{path}: expected "group.name" = "relative.xum" '
                                   f'in [libraries], got {key} = {value!r}')
            index = select(value, ".xum", shared=True)
            if key in libraries:
                raise ProjectError("E_LIBRARY", f"{path}: duplicate extension library {key}")
            libraries[key] = index
        for key, index in libraries.items():
            original, declared = indices.setdefault(key, (index, path))
            if original != index:
                raise ProjectError("E_LIBRARY", f"conflicting library {key}: {declared} selects "
                                   f"{original}, {path} selects {index}", key=key)

        images = {}
        for key, raw in sorted(_table(data, "images", path).items()):
            if (not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", key)
                    or not isinstance(raw, str) or not raw or raw == "-" or Path(raw).is_absolute()
                    or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in raw)):
                raise ProjectError("E_IMAGE", f"{path}: invalid image binding {key}={raw!r}")
            # Snapshots copy regular files. A link in any component could
            # resolve to a different target after relocation.
            file = path.parent
            for part in Path(raw).parts:
                file = file / part
                if file.is_symlink():
                    raise ProjectError("E_IMAGE", f"{path}: symbolic link in image {key}={raw!r}")
            file = file.resolve(strict=True)
            if not file.is_file():
                raise ProjectError("E_INPUT", f"{path}: expected an image file, got {raw!r}")
            images[key] = file

        deps = {}
        for dep, pin in sorted(_table(data, "dependencies", path).items()):
            if not isinstance(pin, dict) or set(pin) != {"path", "version"}:
                raise ProjectError("E_PACKAGE", f"{path}: {dep} needs path and version")
            _package(dep, pin["version"], path)
            unit = load(select(pin["path"], ".toml"), (*chain, path))
            if (dep, pin["version"]) != (unit.name, unit.version):
                raise ProjectError("E_PACKAGE", f"{path}: expected {dep}@{pin['version']}, "
                                   f"got {unit.name}@{unit.version} at {unit.manifest}")
            deps[dep] = unit
        loaded[path] = Project(path, name, version, top, source, libs, timing, params,
                               tests, deps, target, target_files, local_libraries=libraries,
                               local_images=images, library_roots=library_roots,
                               extensions=selected, extension_args=args)
        return loaded[path]

    try:
        project = load(Path(path).resolve(strict=True), ())
        if compiler is not None:
            from .sources import discover
            project = discover(project, Path(compiler).resolve(strict=True))
        _check_images(project)
        return project
    except ProjectError:
        raise
    except (OSError, ValueError, RuntimeError) as error:
        raise ProjectError("E_INPUT", f"{path}: {error}") from error
