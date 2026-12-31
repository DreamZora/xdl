"""Prepare a checked, versioned WorkspaceEdit. No write or applyEdit requests."""
from collections import defaultdict
from dataclasses import replace
import re

from ..project import digest, resolve
from .navigation import Index, instance_type, type_arguments
from .syntax import IDENT, symbols
from .text import path_of


class Stale(ValueError):
    """LSP ContentModified."""


def _snapshot(server, index):
    paths = set(index.members)
    project = server.project
    if project:
        paths.add(project.lockfile)
        for unit in project.units().values():
            paths.add(unit.manifest)
    result = {}
    for path in paths:
        if path in server.docs and path_of(server.docs[path].uri, server.images) != path:
            raise Stale(f"document path changed: {path}")
        if path.is_symlink():
            raise ValueError(f"unexpected symbolic link: {path}")
        if path.exists():
            info = path.stat()
            if not path.is_file() or info.st_nlink != 1:
                raise ValueError(f"rename needs regular, unlinked files: {path}")
            result[path] = (info.st_dev, info.st_ino, info.st_mtime_ns, digest(path))
        else:
            result[path] = None
    return result


def _guard_project(server, index, paths):
    project = server.project
    if not project:
        return
    if resolve(project.manifest) != project:
        raise Stale("project changed; reopen the workspace")
    if paths & set(project.target_files):
        raise ValueError("refusing to edit target package inputs")
    if not (project.dependencies or project.lockfile.exists()):
        return
    # Root-local sources may change without repinning. Packages and transitively
    # imported files are pinned, including private and currently inactive members.
    current = resolve(project.manifest, compiler=server.compiler)
    current.verify_lock()
    editable = {project.source, *project.local_libs} - set(project.target_files)
    if paths - editable:
        raise ValueError("E_LOCK: cannot rename a pinned source")
    declared = {p for unit in current.units().values()
                for p in (unit.source, *unit.local_libs, *(src.path for src in unit.local_imports))}
    if set(index.files) != declared:
        raise ValueError("E_LOCK: open imports differ from locked project")
    for path in index.members - editable:
        if path in server.docs and path.read_bytes() != server.docs[path].text.encode():
            raise ValueError(f"E_LOCK: conflicting overlay for {path}")


def _guard_unchecked(index, target, name):
    # A checked module may contain an unchecked branch or a zero-trip
    # loop. Do not leave matching references there after a preview.
    role = index.roles[target]
    if role not in ("module", "alias", "type"):
        return
    module = role == "module"
    sources = index.files if module else (target.path,)
    for source in sources:
        if index.files[source]["kind"] != "module":
            continue
        tokens = index.tokens[source]
        in_body = False
        for i, word in enumerate(tokens):
            in_body |= word.name == "{"
            if not in_body or word.name != "inst":
                continue
            _, qualifier, callee = instance_type(tokens, i+1)
            if role == "type":
                if callee not in index.targets:
                    start = tokens.index(callee, i+2) + 1
                    if any(arg.name == name for _, arg in type_arguments(tokens, start)):
                        raise ValueError(f"unchecked potential type reference in {source}")
                continue
            potential = callee if module else qualifier
            if potential and potential.name == name and potential not in index.targets:
                raise ValueError(f"unchecked potential reference in {source}")


def _prepare(server, path, params):
    if not server.versioned:
        raise ValueError("rename requires workspaceEdit.documentChanges")
    index = Index(server, path, server.docs)
    site, target = index.find(path, params["position"])
    if not target or index.roles[target] not in ("module", "alias", "type", "const", "const_fn", "local"):
        raise ValueError("select a module, explicit import alias or local compile-time declaration")
    module = index.roles[target] == "module"
    if module and target.path in index.roots:
        raise ValueError("cannot rename the top of a compilation group")
    _guard_unchecked(index, target, target.name)
    paths = {s.path for s in index.uses(target)}
    snapshot = _snapshot(server, index)
    _guard_project(server, index, paths)
    if paths - server.docs.keys():
        raise ValueError(f"open all affected documents before rename: {sorted(paths - server.docs.keys())}")
    if len(paths) > 1 and not server.transactional:
        raise ValueError("multiple files require transactional workspace edits")
    versions = {p: server.docs[p].version for p in paths}
    server.prepared = (site, target, index, snapshot, versions)
    return {"range": site.span(index.lines), "placeholder": target.name}


def _preview(server, before, target, name, limit):
    if not isinstance(name, str) or not re.fullmatch(IDENT, name) or name == target.name:
        raise ValueError("expected a different identifier")
    _guard_unchecked(before, target, name)
    by_file = defaultdict(list)
    for site in before.uses(target):
        by_file[site.path].append(site)
    # Bound a short request that would duplicate a large proposed identifier
    # across many references. Xumi identifiers are ASCII.
    if len(name) * sum(map(len, by_file.values())) > limit:
        raise ValueError("replacement text exceeds the editor limit")
    docs = server.docs.copy()
    changes = []
    for path, sites in by_file.items():
        doc = docs[path]
        # Also refuse shadowing between distinct namespaces, even when a
        # particular Xumi construct would still compile.
        if any(s["name"] == name for s in symbols(doc.uri, doc.text)):
            raise ValueError(f"{name} would shadow a declaration in {path}")
        lines = before.lines[path].copy()
        edits = []
        for s in reversed(sites):
            edits.append({"range": s.span(before.lines), "newText": name})
            line = lines[s.row]
            lines[s.row] = line[:s.column] + name + line[s.column+len(s.name):]
        docs[path] = replace(doc, text="\n".join(lines))
        changes.append({"textDocument": {"uri": doc.uri, "version": doc.version}, "edits": edits})
    after = Index(server, target.path, docs)
    if (before.roots != after.roots or before.files.keys() != after.files.keys()
            or before.edges != after.edges or before.bindings != after.bindings):
        raise ValueError("rename would change a binding or instance edge")
    for path, row in before.files.items():
        original, actual = dict(row), dict(after.files[path])
        if before.roles[target] == "module" and path == target.path:
            original["name"] = name
        if path in by_file:
            original.pop("sha256")
            actual.pop("sha256")
        if original != actual:
            raise ValueError(f"rename would change source ownership: {path}")
    # Check every original use, including unaffected ones, after shifting
    # same-line columns by exactly the edits before the original token.
    shifted = {}
    delta = defaultdict(int)
    for site in sorted(before.targets):
        key = site.path, site.row
        update = before.targets[site] == target
        shifted[site] = replace(site, column=site.column+delta[key], name=name if update else site.name)
        if update:
            delta[key] += len(name)-len(site.name)
    if {shifted[s]: shifted[t] for s, t in before.targets.items()} != after.targets:
        raise ValueError("rename changed reference ownership")
    return {"documentChanges": changes}


def rename(server, method, path, params, limit):
    prepared, server.prepared = server.prepared, None
    if path in server.images or path.suffix != ".xum":
        raise ValueError("rename requires a Xumi source document")
    version = params["textDocument"].get("version", server.docs[path].version)
    if type(version) is not int or version != server.docs[path].version:
        raise Stale("outdated text document")
    if method == "textDocument/prepareRename":
        return _prepare(server, path, params)
    if not prepared:
        raise Stale("prepareRename required on the current snapshot")
    site, target, index, snapshot, versions = prepared
    if (path != site.path or index.find(path, params["position"])[0] != site
            or any(p not in server.docs or server.docs[p].version != v for p, v in versions.items())
            or _snapshot(server, index) != snapshot):
        raise Stale("source or rename selection changed")
    result = _preview(server, index, target, params["newName"], limit)
    _guard_project(server, index, set(versions))
    if _snapshot(server, index) != snapshot:
        raise Stale("source changed during rename")
    return result
