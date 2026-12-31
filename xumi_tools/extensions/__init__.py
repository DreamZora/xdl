"""Resolve explicit local Xumi packages as data. No directory scans or activation."""
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import tomllib

ID = r"[A-Za-z_][A-Za-z_0-9]*"
KEY = rf"{ID}(?:\.{ID})*"
SECTIONS = {"schema", "name", "version", "dependencies", "files", "libraries", "tools", "bindings"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def valid(value, pattern=KEY):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def relative(value):
    return isinstance(value, str) and bool(value) and "\x00" not in value and not Path(value).is_absolute()


def package_path(base, path):
    # Like Xumi source roots, cancel ".." before following directory symlinks.
    return (base / os.path.normpath(path)).resolve()


def table(data, section, path, pattern=ID):
    items = data.get(section, {})
    require(isinstance(items, dict) and all(valid(k, pattern) for k in items),
            f"{path}: invalid [{section}] or key")
    return items


def file_digest(path):
    with path.open("rb") as file:
        h = sha256()
        while block := file.read(256 * 1024):
            h.update(block)
    return h.hexdigest()


@dataclass(frozen=True)
class Package:
    directory: Path
    name: str
    version: str
    files: dict[str, Path]
    libraries: dict[str, Path]
    tools: dict[str, Path]
    bindings: dict
    dependencies: dict[str, Path]
    hashes: dict[Path, str]


def read_package(directory, owners):
    path = directory / "package.toml"

    def claim(source, description):
        try:
            meta = source.lstat()
        except OSError as exc:
            raise ValueError(f"{path}: missing {description}: {exc}") from exc
        require(stat.S_ISREG(meta.st_mode) and source.resolve() == source,
                f"{path}: indirect or non-regular {description}")
        identity = (meta.st_dev, meta.st_ino)
        if identity in owners:
            raise ValueError(f"{path}: duplicate package input {source} also used as {owners[identity]}")
        owners[identity] = source

    claim(path, "manifest")
    raw = path.read_bytes()
    try:
        data = tomllib.loads(raw.decode())
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    name, version = data.get("name"), data.get("version")
    require(type(data.get("schema")) is int and data["schema"] == 1 and
            valid(name) and valid(version, r"[0-9]+\.[0-9]+\.[0-9]+"),
            f"{path}: expected schema 1, name and numeric major.minor.patch")
    require(data.keys() <= SECTIONS, f"{path}: unknown fields {sorted(data.keys()-SECTIONS)}")
    files, hashes = {}, {path: sha256(raw).hexdigest()}
    for key, value in table(data, "files", path).items():
        require(relative(value), f"{path}: expected relative path for files.{key}")
        source = directory / value
        claim(source, f"file {key}={value}")
        files[key] = source
        hashes[source] = file_digest(source)

    def references(section, suffix, pattern):
        selected = {}
        for key, file_id in table(data, section, path, pattern).items():
            require(valid(file_id, ID) and file_id in files and files[file_id].suffix == suffix,
                    f"{path}: {section}.{key} requires the ID of a {suffix} file")
            selected[key] = files[file_id]
        return selected

    libraries = references("libraries", ".xum", KEY)
    tools = references("tools", ".py", ID)
    bindings = table(data, "bindings", path)
    if bindings:
        from xumi_tools.bind import validate
        try:
            validate(bindings, files)
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc
    dependencies = {}
    for dep, entry in table(data, "dependencies", path, KEY).items():
        require(relative(entry), f"{path}: expected a package directory for {dep}")
        dependencies[dep] = package_path(directory, entry)
    require(files or dependencies or bindings, f"{path}: empty extension")
    return Package(directory, name, version, files, libraries, tools, bindings, dependencies, hashes)


@dataclass(frozen=True)
class Selection:
    base: Path
    packages: dict[str, Package]  # Only explicitly published roots, keyed by local name.
    closure: dict[str, Package]  # Includes private dependencies, keyed by declared name.
    libraries: dict[str, Path]
    files: tuple[Path, ...]

    def lock(self):
        """Anchor paths at the project, not at the machine where the lock was made."""
        return {
            "format": "xumi-extensions-v1",
            "roots": {key: pkg.name for key, pkg in self.packages.items()},
            "packages": {
                name: {
                    "version": pkg.version,
                    "path": os.path.relpath(pkg.directory, self.base),
                    "dependencies": sorted(pkg.dependencies),
                    "files": {p.relative_to(pkg.directory).as_posix(): digest
                              for p, digest in sorted(pkg.hashes.items())},
                }
                for name, pkg in self.closure.items()
            },
        }


def resolve(paths, *, base, aliases=None):
    """Resolve a closed set of directory arguments, relative to base if needed."""
    base = Path(base).resolve()

    directories = [package_path(base, p) for p in paths]
    require(len(set(directories)) == len(directories), "duplicate extension directory")
    aliases = {package_path(base, p): key for p, key in (aliases or {}).items()}
    require(aliases.keys() <= set(directories), "alias without matching extension")
    loaded, closure, visiting, owners = {}, {}, [], {}

    def visit(folder):
        if folder in visiting:
            raise ValueError("extension cycle: " + " -> ".join(map(str, [*visiting, folder])))
        if folder in loaded:
            return loaded[folder]
        require(len(visiting) < 128, f"{folder}: extension dependency depth limit")
        pkg = read_package(folder, owners)
        if pkg.name in closure:
            raise ValueError(f"conflicting extension {pkg.name}: {closure[pkg.name].directory}, {folder}")
        closure[pkg.name] = pkg
        visiting.append(folder)
        for expected, dep in sorted(pkg.dependencies.items()):
            actual = visit(dep).name
            require(actual == expected, f"{folder}: expected dependency {expected}, got {actual}")
        visiting.pop()
        loaded[folder] = pkg
        return pkg

    public, libraries = {}, {}
    for directory in sorted(directories):
        pkg = visit(directory)
        alias = aliases.get(directory, pkg.name)
        require(valid(alias) and alias not in public, f"{directory}: invalid or duplicate alias {alias}")
        public[alias] = pkg
        for short, entry in pkg.libraries.items():
            key = f"{alias}.{short}"
            require(key not in libraries, f"ambiguous exported library {key}")
            libraries[key] = entry
    inputs = tuple(sorted(owners.values()))
    return Selection(base, dict(sorted(public.items())), dict(sorted(closure.items())), libraries, inputs)
