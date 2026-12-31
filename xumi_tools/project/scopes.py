"""Check extension visibility against the compiler's complete import graph."""
from pathlib import Path

from .manifest import ProjectError


def library_bindings(selection):
    """Candidate keys for discovery. Only the caller's aliases are public."""
    bindings = dict(selection.libraries)
    for package in selection.closure.values():
        for name, path in package.libraries.items():
            key = f"{package.name}.{name}"
            if bindings.setdefault(key, path) != path:
                raise ProjectError("E_EXTENSION", f"conflicting extension library {key}")
    return bindings


def validate_sources(selection, inventory, directory=None, *, expose=True):
    """Verify every membership and import, including unused and relative ones.

    The candidate set for discovery includes private packages. Access is
    granted per edge, never by the presence of a key in that set. A child
    project cannot use even the root's explicit public aliases.
    """
    directory = Path.cwd() if directory is None else Path(directory)
    if (inventory.get("format") != "xumi-source-graph-v1"
            or not all(isinstance(inventory.get(k), list)
                       for k in ("files", "bindings", "relative_bindings"))):
        raise ProjectError("E_SOURCES", "extensions require --emit source-graph")
    files = {row["path"]: row for row in inventory["files"]}
    paths = {name: (directory / name).resolve(strict=True) for name in files}
    owners = {path: package for package in selection.closure.values()
              for path in package.files.values()}
    public = selection.libraries if expose else {}
    identities = None
    for name, row in files.items():
        package = owners.get(paths[name])
        if package is None:
            # Copying a snapshot breaks hard links. Check before copying,
            # including registered inputs the compiler did not need to read.
            meta = paths[name].stat()
            if meta.st_nlink > 1:
                if identities is None:
                    identities = {}
                    for path in owners:
                        item = path.stat()
                        identities[item.st_dev, item.st_ino] = path
                original = identities.get((meta.st_dev, meta.st_ino))
                if original:
                    raise ProjectError("E_EXTENSION", f"{name}: undeclared alias of {original}")
        if package and package.hashes[paths[name]] != row["sha256"]:
            raise ProjectError("E_CHANGED", f"{name}: extension changed during source discovery")
        if row["kind"] == "module":
            index = row.get("owner")
            if index is None:
                if package or row["library"] is not None:
                    raise ProjectError("E_EXTENSION", f"{name}: missing owning library")
                continue
            if index not in files or files[index]["kind"] != "library":
                raise ProjectError("E_SOURCES", f"{name}: invalid owning library {index}")
            if package is not owners.get(paths[index]):
                raise ProjectError("E_EXTENSION", f"{index}: member {name} must belong to the same [files]")

    for field in ("bindings", "relative_bindings"):
        logical = field == "bindings"
        for edge in inventory[field]:
            caller, target = edge["source"], edge["path"]
            if (caller not in files or files[caller]["kind"] != "module"
                    or target not in files or files[target]["kind"] != "library"):
                raise ProjectError("E_SOURCES", f"invalid import {caller} -> {target}")
            key = edge["key"] if logical else None
            source, dest = owners.get(paths[caller]), owners.get(paths[target])
            if source is None:
                if dest is None:
                    continue
                allowed = (public.get(key) == paths[target] if logical
                           else paths[target] in public.values())
            elif dest is None:
                allowed = False
            elif source is dest and not logical:
                # Relative imports can reach this package's internal indices.
                allowed = True
            else:
                exported = any(path == paths[target] and (not logical or key == f"{dest.name}.{name}")
                               for name, path in dest.libraries.items())
                allowed = exported and (source is dest or dest.name in source.dependencies)
            if not allowed:
                site = dict(file=caller, line=edge["line"], column=edge["column"])
                raise ProjectError("E_EXTENSION",
                                   f"{caller}:{site['line']}:{site['column']}: inaccessible library "
                                   f"{key or target} ({target})", primary=site)
