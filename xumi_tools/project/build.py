"""Isolated Xumi compilation with optional, content-addressed local reuse."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from ..ir import MODULE_FORMATS, PROJECT_FORMATS
from ..notices import parameter_notices
from .manifest import ProjectError, digest, encoded, resolve

EMITS = ("ir", "signature", "sv", "v", "timing")


@dataclass(frozen=True)
class Build:
    report: dict
    artifacts: dict


def _hash(value):
    return sha256(encoded(value)).hexdigest()


def _publish(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(contents)
            temp.close()
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def _snapshot(project, directory, compiler):
    files = {p for unit in project.units().values() for p in unit.files()}
    roots = {p for unit in project.units().values() for p in unit.library_roots}
    root = Path(os.path.commonpath(list(files | roots)))

    def dest(path):
        return directory / path.relative_to(root)

    # Even roots without candidates must exist in the isolated build.
    for path in roots:
        dest(path).mkdir(parents=True, exist_ok=True)
    for path in files:
        dest(path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest(path))
    copied = resolve(dest(project.manifest), compiler=compiler,
                     extensions=[dest(p) for p in project.extension_args])
    if copied.records() != project.records() or copied.target != project.target:
        raise ProjectError("E_CHANGED", "inputs changed while copying or are not relocatable")
    return copied


def _check_image_scope(unit, graph, owners):
    """The same imported definition may be instantiated by several packages."""
    scopes = {name: pkg.images for name, pkg in unit.units().items()}
    pending = [(graph["top"], unit.name)]
    visited = set()
    while pending:
        key, caller = pending.pop()
        node = graph["definitions"][key]
        source = (unit.manifest.parent / node["source"]).resolve()
        # A package starts its own scope. A library inherits its caller's scope.
        owner = owners[source].name if source in owners else caller
        if (key, owner) in visited:
            continue
        visited.add((key, owner))
        for bank in node.get("memories", {}).values():
            image = bank.get("image")
            if image and image not in scopes[owner]:
                raise ProjectError("E_IMAGE", f"{owner}: undeclared image {image} in {node['module']}",
                                   unit=owner, primary=dict(file=node["source"], **bank["init_at"]))
        pending.extend((edge["definition"], owner) for edge in node.get("instances", {}).values())


def check_boundaries(unit, graph):
    """Check real instance edges, including edges inside private definitions."""
    if graph.get("format") in MODULE_FORMATS:
        return
    if graph.get("format") not in PROJECT_FORMATS:
        raise ProjectError("E_TOOL", "unsupported project IR format")
    owners = {p: owner for owner in unit.units().values()
              for p in (owner.source, *owner.local_libs)}

    imported = {src.path: src for owner in unit.units().values() for src in owner.local_imports}

    def locate(node):
        source = (unit.manifest.parent / node["source"]).resolve()
        if source not in imported and source not in owners:
            raise ProjectError("E_VISIBILITY", f"unknown source {node['source']} in project IR")
        return source

    def library_edge(caller, callee):
        # Rust checks individual import declarations. The package view adds
        # ownership, which an unqualified member reference cannot override.
        if callee not in imported:
            return False
        member = imported[callee]
        if caller in imported:
            parent = imported[caller]
            return member.public or (parent.key, parent.library) == (member.key, member.library)
        return member.public and member in owners[caller].local_imports

    # Direct IR consumers (e.g. timing) may link every package at once.
    if unit.images and unit.dependencies:
        _check_image_scope(unit, graph, owners)
    definitions = graph["definitions"]
    for parent in definitions.values():
        caller = locate(parent)
        for instance, edge in parent.get("instances", {}).items():
            child = definitions[edge["definition"]]
            source = locate(child)
            if caller in imported or source in imported:
                if library_edge(caller, source):
                    continue
                raise ProjectError("E_VISIBILITY", f"{parent['module']}.{instance}: "
                                   f"cannot access {child['module']} across a library boundary",
                                   primary=dict(file=parent["source"], **edge["at"]))
            owner, callee = owners[caller], owners[source]
            if owner is callee:
                continue
            if callee.name not in owner.dependencies or source != callee.source:
                raise ProjectError("E_VISIBILITY", f"{owner.name}: {parent['module']}.{instance} "
                                   f"requires a direct dependency exporting {child['module']}",
                                   primary=dict(file=parent["source"], **edge["at"]),
                                   provider=callee.name)


def _trace(path, rows, events):
    samples = path.read_bytes().splitlines()
    counter = "event" if events else "sample"
    count = len(samples)
    end = {"status": "ok", "engine": "interpreter", counter + "s": count, "checked": count}
    if not count or len(rows) != count + 1 or encoded(rows[-1]) != encoded(end):
        raise ProjectError("E_TRACE", f"{path.name}: expected {count} checked {counter}s and completion")
    for index, (raw, row) in enumerate(zip(samples, rows), 1):
        stimulus = json.loads(raw)
        if not stimulus.get("expect") or row.get(counter) != index:
            raise ProjectError("E_TRACE", f"{path.name}:{index}: incomplete sample or expectation")
        for field, phase in (("before", "before"), ("expect", "after")):
            if field in stimulus and encoded(stimulus[field]) != encoded(row.get(phase)):
                raise ProjectError("E_TRACE", f"{path.name}:{index}: incomplete or wrong {phase}")
    return dict(**end, sha256=_hash(rows))


def _compile(unit, compiler, events):
    base = dict(version=1, top=unit.relative(unit.source), params=unit.params,
                libs=[unit.relative(p) for p in unit.libs],
                timing=sorted(unit.relative(p) for p in unit.timing))
    if unit.libraries:
        base["libraries"] = unit.library_paths()
    if unit.images:
        base["images"] = unit.image_paths()
    requests = [dict(base, emit=EMITS)]
    mode = "events" if events else "sim"
    requests.extend({**base, mode: unit.relative(p)} for p in unit.tests.values())
    payload = "".join(json.dumps(req) + "\n" for req in requests).encode()
    result = subprocess.run([compiler, "--session-v1"], input=payload, cwd=unit.manifest.parent,
                            capture_output=True, timeout=90)
    answers = [json.loads(line) for line in result.stdout.splitlines()]
    for name, answer in zip([None, *unit.tests], answers):
        if answer.get("ok") is False:
            info = answer.get("diagnostic", {})
            raise ProjectError(info.get("code", "E_BUILD"), info.get("message", "compiler failed"),
                               unit=unit.name, test=name, diagnostic=info)
    if (result.returncode or len(answers) != len(requests)
            or any(row.get("ok") is not True or row.get("version") != 1 for row in answers)):
        raise ProjectError("E_TOOL", f"{unit.name}: invalid compiler response, exit {result.returncode}",
                           stderr=result.stderr.decode(errors="replace")[:1000])
    if answers[0]["top"] != unit.top:
        raise ProjectError("E_TOP", f"{unit.name}: expected {unit.top}, got {answers[0]['top']}")
    artifacts = answers[0]["artifacts"]
    if set(artifacts) != set(EMITS):
        raise ProjectError("E_TOOL", f"{unit.name}: missing compiler artifacts")
    check_boundaries(unit, artifacts["ir"])
    traces = {name: _trace(path, reply["trace"], events)
              for (name, path), reply in zip(unit.tests.items(), answers[1:])}
    # Emission and every test elaborate the same unit. Keep each reported
    # specialization once, with unit-relative paths for relocatable reuse.
    notices = {}
    try:
        for answer in answers:
            for item in parameter_notices(answer):
                source = unit.relative(unit.manifest.parent / item["source"])
                notice = dict(item, source=source)
                notices[encoded(notice)] = notice
    except ValueError as error:
        raise ProjectError("E_TOOL", f"{unit.name}: {error}") from error
    # In the private cache an empty list records that we checked for notices.
    # The public report and the wire protocol omit the field when empty.
    return dict(artifacts=artifacts, traces=traces, notices=list(notices.values()))


def _cached(path, key, unit):
    try:
        record = json.loads(path.read_bytes())
        value = record["result"]
        if record["sha256"] != _hash([key, value]) or set(value["artifacts"]) != set(EMITS):
            raise ValueError("checksum or artifact mismatch")
        if "notices" not in value:
            # An older Python driver could have used this same compiler but
            # discarded all notices. A lexical hint can only force a rebuild.
            sources = (unit.source, *unit.libs, *unit.imports)
            for source in sources:
                data = source.read_bytes()
                if b"@" in data and b"verified" in data:
                    return None
        elif value["notices"] != []:
            parameter_notices(value)
        return value
    except (KeyError, TypeError, ValueError) as error:
        raise ProjectError("E_CACHE", f"{path}: invalid cached unit: {error}") from error


def _reuse_candidate(cache, hints, records, cache_key):
    previous = hints.alternate(records)
    if previous is None:
        return None
    key = cache_key(previous)
    entry = cache / (key + ".json")
    if not entry.exists():
        return None
    candidate = _cached(entry, key, hints.unit)
    if candidate is None:
        return None
    ir = candidate["artifacts"]["ir"]
    if not hints.accepts(ir):
        return None
    check_boundaries(hints.unit, ir)
    return candidate


def _build(project, compiler, cache, events, reuse_unused, report_root):
    identity = digest(compiler)
    results, pending, checked = {}, {}, {}
    for name, unit in project.units().items():
        def cache_key(inputs):
            return _hash(["xumi-unit-v1", identity, events, name, inputs, unit.target])

        records = unit.records(compiler_only=True)
        key = cache_key(records)
        entry = cache / (key + ".json") if cache else None
        value = hints = None
        if entry and entry.exists():
            value = _cached(entry, key, unit)
        elif entry and reuse_unused:
            from .reuse import Hints
            hints = Hints(unit, cache, compiler, checked)
            value = _reuse_candidate(cache, hints, records, cache_key)
        state = "reused"
        if value is None:
            value = _compile(unit, compiler, events)
            state = "rebuilt"
            # No synthetic entries under a new content key. Conservative
            # clients sharing this cache only see actual compiled artifacts.
            if entry:
                pending[entry] = encoded(dict(result=value, sha256=_hash([key, value])))
            if hints:
                hints.remember(value["artifacts"]["ir"], pending)
        artifacts = value["artifacts"]
        results[name] = dict(top=unit.top, state=state, key=key, traces=value["traces"],
                             signature=artifacts["signature"],
                             sha256={kind: sha256(data.encode()).hexdigest()
                                     if isinstance(data, str) else _hash(data)
                                     for kind, data in artifacts.items()})
        if value.get("notices"):
            # Cache entries belong to the unit. Reports use the requested
            # manifest as the common base, including when passed --unit.
            results[name]["notices"] = [
                dict(item, source=report_root.relative(unit.manifest.parent / item["source"]))
                for item in value["notices"]
            ]
        if unit.images:
            results[name]["images"] = unit.image_paths()
        if unit.libraries:
            graph = artifacts["ir"]
            definitions = graph.get("definitions", {unit.top: graph})
            active = {node["source"] for node in definitions.values()}
            members = {unit.relative(src.path) for package in unit.units().values()
                       for src in package.local_imports if src.kind == "module"}
            results[name].update(libraries=unit.library_paths(local=True),
                                 bindings=list(unit.bindings),
                                 instantiated=sorted(active),
                                 unused_members=sorted(members - active))
    if identity != digest(compiler):
        raise ProjectError("E_CHANGED", "compiler changed during build")
    for path, contents in pending.items():
        _publish(path, contents)
    report = dict(format="xumi-build-v1", status="passed", unit=project.name,
                  compiler_sha256=identity, units=results)
    if project.extensions:
        report["extensions"] = project.extensions.lock()
    if project.libraries:
        # Shared importers appear in multiple package closures. Their paths
        # in records() have already been rebased to the selected project.
        edges = {(edge["source"], edge["key"]): edge for rec in project.records().values()
                 for edge in rec.get("bindings", [])}
        report.update(libraries=project.library_paths(),
                      bindings=[edges[key] for key in sorted(edges)])
    return Build(report, artifacts)


def build(manifest, compiler, *, cache=None, locked=False, write_lock=False, events=False, unit=None,
          reuse_unused=False, extensions=()):
    """Build a project or unit, publishing locks only on success.

    reuse_unused is an opt-in experiment, with the same full cache keys and lock.
    """
    if write_lock and (locked or unit):
        raise ProjectError("E_LOCK", "write_lock needs a complete unlocked build")
    compiler = Path(compiler).resolve(strict=True)
    project = resolve(manifest, compiler=compiler, extensions=extensions)
    check = not write_lock and (locked or project.dependencies or project.lockfile.exists())
    if check:
        project.verify_lock()
    if write_lock and any(project.lockfile in pkg.files() for pkg in project.units().values()):
        raise ProjectError("E_LOCK", f"{project.lockfile}: cannot replace a declared input")
    with TemporaryDirectory(prefix="xumi-project-") as temp:
        copied = _snapshot(project, Path(temp), compiler)
        if check and encoded(copied.lock()) != project.lockfile.read_bytes():
            raise ProjectError("E_LOCK", "snapshot does not match dependency lock")
        if unit and unit not in copied.units():
            raise ProjectError("E_PACKAGE", f"unknown unit {unit}")
        selected = copied.units()[unit] if unit else copied
        result = _build(selected, compiler, Path(cache) if cache else None, events,
                        reuse_unused, report_root=copied)
        if write_lock:
            _publish(project.lockfile, encoded(copied.lock()))
        return result
