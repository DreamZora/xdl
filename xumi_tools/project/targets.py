"""Lock an explicitly selected local package graph without executing its contents."""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tomllib

ROLES = ("device", "primitive", "toolchain")


def _read(path):
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _relative(path, base):
    return os.path.relpath(path, base)


def _input(base, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute():
        raise ValueError(f"{base}: expected relative package path, got {name!r}")
    path = (base / name).resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"not a package file: {path}")
    return path


def _table(data, name, path):
    table = data.get(name, {})
    if not isinstance(table, dict) or not all(table):
        raise ValueError(f"{path}: expected [{name}] with nonempty keys")
    return table


@dataclass(frozen=True)
class Package:
    path: Path
    kind: str
    name: str
    version: str
    config: dict
    files: dict[str, Path]
    libs: tuple[Path, ...]
    requires: dict[str, "Package"]

    def record(self, base):
        def file(path):
            return dict(path=_relative(path, base), sha256=sha256(path.read_bytes()).hexdigest())

        return dict(**file(self.path), kind=self.kind, version=self.version,
                    config=self.config, files={key: file(path) for key, path in self.files.items()},
                    libs=[_relative(p, base) for p in self.libs],
                    requires={name: dep.version for name, dep in self.requires.items()})


@dataclass(frozen=True)
class Target:
    base: Path
    device: Package
    primitive: Package
    toolchain: Package
    packages: dict[str, Package]

    _lock: dict

    def lock(self):
        """The resolution-time snapshot. Re-resolve to detect subsequent edits."""
        return deepcopy(self._lock)


def closure(lock, role):
    """The lock subset actually reachable from this entry point."""
    records = {}

    def visit(name):
        if name not in records:
            records[name] = lock["packages"][name]
            for dep in records[name]["requires"]:
                visit(dep)

    visit(lock["selected"][role])
    return records


def resolve(manifest: Path, data=None, *, source_suffix: str = ".xum") -> Target:
    """Pinned replays supply the suffix of their revision; never infer it from package files."""
    manifest = manifest.resolve(strict=True)
    data = _read(manifest) if data is None else data
    selection = data.get("target")
    if not isinstance(selection, dict) or selection.keys() != set(ROLES):
        raise ValueError(f"{manifest}: [target] requires exactly {', '.join(ROLES)}")
    packages, loaded = {}, {}

    def load(path, chain=()):
        if path in chain:
            raise ValueError("package cycle: " + " -> ".join(map(str, (*chain, path))))
        if path in loaded:
            return loaded[path]
        raw = _read(path)
        extra = raw.keys() - {"schema", "kind", "name", "version", "config", "files", "libs", "requires"}
        if extra:
            raise ValueError(f"{path}: unknown package fields {sorted(extra)}")
        if type(raw.get("schema")) is not int or raw["schema"] != 1:
            raise ValueError(f"{path}: expected package schema = 1")
        kind, name, version = (raw.get(k) for k in ("kind", "name", "version"))
        if kind not in ROLES + ("support",):
            raise ValueError(f"{path}: unknown package kind {kind!r}")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{path}: missing package name")
        if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise ValueError(f"{path}: expected numeric package version x.y.z")
        config = _table(raw, "config", path)
        try:
            json.dumps(config, allow_nan=False)
        except (TypeError, ValueError) as err:
            raise ValueError(f"{path}: config must be JSON-compatible") from err
        files = {key: _input(path.parent, value)
                 for key, value in sorted(_table(raw, "files", path).items())}
        keys = raw.get("libs", [])
        if (not isinstance(keys, list) or any(not isinstance(k, str) or k not in files
                or files[k].suffix != source_suffix for k in keys) or len(set(keys)) != len(keys)):
            raise ValueError(f"{path}: libs must be distinct {source_suffix} keys from [files]")
        requires = {}
        for dep, pin in sorted(_table(raw, "requires", path).items()):
            if not isinstance(pin, dict) or pin.keys() != {"path", "version"}:
                raise ValueError(f"{path}: dependency {dep} requires path and version")
            pkg = load(_input(path.parent, pin["path"]), (*chain, path))
            if (pkg.name, pkg.version) != (dep, pin["version"]):
                raise ValueError(f"{path}: expected {dep}@{pin['version']}, "
                                 f"got {pkg.name}@{pkg.version} in {pkg.path}")
            requires[dep] = pkg
        if name in packages:
            raise ValueError(f"duplicate package {name}: {packages[name].path} and {path}")
        pkg = Package(path, kind, name, version, config, files,
                      tuple(files[k] for k in sorted(keys)), requires)
        packages[name] = loaded[path] = pkg
        return pkg

    selected = {}
    for role in ROLES:
        pkg = load(_input(manifest.parent, selection[role]))
        if pkg.kind != role:
            raise ValueError(f"{manifest}: expected {role}, got {pkg.kind} in {pkg.path}")
        selected[role] = pkg
    packages = dict(sorted(packages.items()))
    lock = dict(schema=1, selected={role: pkg.name for role, pkg in selected.items()},
                packages={name: pkg.record(manifest.parent) for name, pkg in packages.items()})
    return Target(manifest.parent, **selected, packages=packages, _lock=deepcopy(lock))
