"""Explicit dependencies. No filesystem access to Git origins during resolution."""

import os
from pathlib import Path
import re
import tomllib
from urllib.parse import urlsplit

from xumi_tools.project.manifest import ProjectError, validate_library_key


def source_path(value):
    if (not isinstance(value, str) or not value.endswith(".xum")
            or any(c in value for c in ("\\", ":")) or not value.isprintable()
            or any(part in ("", ".", "..") or part.lower() == ".git" or part.endswith((" ", "."))
                   for part in value.split("/"))):
        raise ProjectError("E_VENDOR_PATH", f"expected a relative .xum path, got {value!r}")
    return value


def origin(value):
    if not isinstance(value, str) or not value or not value.isprintable():
        raise ProjectError("E_VENDOR_ORIGIN", "expected local path or HTTPS Git URL")
    if value.startswith("https://"):
        # No helper syntax, credentials, query, fragment, or ambiguous URL escaping.
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(:[0-9]+)?/[a-zA-Z0-9_.~/-]+", value):
            raise ProjectError("E_VENDOR_ORIGIN", "invalid HTTPS Git URL")
        parsed = urlsplit(value)
        try:
            port = parsed.port
        except ValueError as error:
            raise ProjectError("E_VENDOR_ORIGIN", "invalid HTTPS port") from error
        if port == 0 or any(p in ("", ".", "..") for p in parsed.path[1:].split("/")):
            raise ProjectError("E_VENDOR_ORIGIN", "invalid HTTPS Git URL")
        return parsed.hostname, port or 443, parsed.path
    if ":" in value or "\\" in value or value.startswith(("-", "//", "~")):
        raise ProjectError("E_VENDOR_ORIGIN", "use a local directory or an https:// URL")
    return None


def load(manifest):
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    if (set(data) != {"version", "source"} or type(data["version"]) is not int
            or data["version"] != 1 or not isinstance(data["source"], list) or not data["source"]):
        raise ProjectError("E_VENDOR_SPEC", "expected version = 1 and [[source]] entries")
    sources, bindings, revisions = {}, {}, {}
    for row in data["source"]:
        if not isinstance(row, dict) or set(row) != {"name", "git", "rev", "files", "libraries"}:
            raise ProjectError("E_VENDOR_SPEC", "each source needs name, git, rev, files and libraries")
        name, rev, git = row["name"], row["rev"], row["git"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name):
            raise ProjectError("E_VENDOR_PATH", f"invalid source directory: {name!r}")
        if not isinstance(rev, str) or not re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", rev):
            raise ProjectError("E_VENDOR_REV", f"{name}: expected a full lowercase commit ID")
        # Lexical normalization does not touch a missing or disconnected origin.
        key = origin(git) or os.path.abspath(manifest.parent / git)
        if name in sources or revisions.setdefault(key, rev) != rev:
            raise ProjectError("E_VENDOR_CONFLICT", f"{name}: duplicate name or conflicting revision")
        files = row["files"]
        if not isinstance(files, list) or not files:
            raise ProjectError("E_VENDOR_SPEC", f"{name}: expected nonempty files list")
        paths = sorted(source_path(p) for p in files)
        names = set(paths)
        if len(names) != len(paths) or any(str(d) in names for p in paths for d in Path(p).parents):
            raise ProjectError("E_VENDOR_PATH", f"{name}: overlapping file names")
        libraries = row["libraries"]
        if not isinstance(libraries, dict) or not libraries:
            raise ProjectError("E_VENDOR_SPEC", f"{name}: expected library bindings")
        for library, entry in libraries.items():
            validate_library_key(library)
            if source_path(entry) not in paths:
                raise ProjectError("E_VENDOR_PATH", f"{name}: missing index in files: {entry}")
            if library in bindings:
                raise ProjectError("E_VENDOR_CONFLICT", f"duplicate library: {library}")
            bindings[library] = f"vendor/{name}/{entry}"
        sources[name] = dict(git=git, rev=rev, files=paths, libraries=libraries)

    project = tomllib.loads((manifest.parent / "xumi.toml").read_text(encoding="utf-8"))
    declared = project.get("libraries")
    if not isinstance(declared, dict):
        raise ProjectError("E_LIBRARY", "expected [libraries] in xumi.toml")
    for key, path in bindings.items():
        if declared.get(key) != path:
            raise ProjectError("E_LIBRARY", f"{key}: expected {path!r}, got {declared.get(key)!r}")
    for key, path in declared.items():
        if not isinstance(path, str):
            raise ProjectError("E_LIBRARY", f"{key}: expected a path")
        local = Path(os.path.abspath(manifest.parent / path))
        if key not in bindings and manifest.parent / "vendor" in local.parents:
            raise ProjectError("E_LIBRARY", f"{key}: unpinned vendor path")
    return sources, bindings
