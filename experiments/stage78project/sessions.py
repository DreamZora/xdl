"""Repeated full-request checks, with one new process per independent reference."""

from hashlib import sha256
import json
import os

from . import (ADAPTER, ALT, BUFFER, DEP, INDEX, LIB, LIBRARY, LOCK, MEMBER,
               MODEL, ORIGINAL, PACKAGE, PKG, REVERSED, ROOT, SWAP, TOP,
               inputs, require)
from .driver import TARGETS, lock, options, request, run, session


def compare(compiler, work, send, stats, name, data, *, error=None, y=ORIGINAL, root=LIB):
    # Compare streamed and non-streamed responses in addition to cold and live.
    with session(compiler, work) as fresh:
        cold = fresh(data)
    hot = send(dict(data, stream_trace=True))
    require(hot["ok"] == cold["ok"] == (error is None), (name, hot.get("diagnostic"), error))
    if error:
        require(hot == cold and set(hot) == {"ok", "version", "diagnostic"}, name)
        issue = hot["diagnostic"]
        require(issue["code"] == error, (name, issue))
        location = issue.get("primary")
        if location:
            location["file"] = location["file"].removeprefix(str(work)+"/")
        stats[name] = dict(error=error, location=location)
        return
    for field in ("top", "version", "artifacts", "trace"):
        require(cold[field] == hot[field], f"{name}: cold and hot differ in {field}")
    outputs = hot["artifacts"]
    require(set(outputs) == set(TARGETS), f"{name}: missing artifact")
    rows = hot["trace"]
    require([row["after"]["y"] for row in rows[:-1]] == y and rows[-1] ==
            dict(status="ok", checked=0, samples=4, engine="interpreter"), rows)
    graph = outputs["source-graph"]
    paths = {entry["path"]: entry for entry in graph["files"]}
    require(len(paths) == len(graph["files"]) == 8, name)
    for path, info in paths.items():
        actual = work / path
        edits = data.get("overlays", {})
        content = edits[str(actual)].encode() if str(actual) in edits else actual.read_bytes()
        require(sha256(content).hexdigest() == info["sha256"], f"{name}: stale source {path}")
    require(paths[f"{root}/{MEMBER}"]["owner"] == f"{root}/{INDEX}", name)
    require({row["key"] for row in graph["bindings"]} == {"scope.io", "flow.logic", "tone.impl"},
            "missing dependency edge")
    require(outputs["extension-lock"] == json.loads((work/LOCK).read_text()), name)
    require(cold["plan_reused"] is False, "cold process unexpectedly reused a plan")
    stats[name] = dict(y=y, root=root, plan_reused=hot["plan_reused"])
    return outputs


def exercise(compiler, work):
    original = lock(compiler, work)
    stats = {}
    with session(compiler, work) as send:
        def visit(name, *, error=None, y=ORIGINAL, root=LIB, **kwargs):
            data = {k: v for k, v in request(**kwargs).items() if v is not None}
            return compare(compiler, work, send, stats, name, data, error=error, y=y, root=root)

        expected = visit("first")
        for target in TARGETS:
            raw = run(compiler, work, *options(), "--emit", target)
            actual = raw if isinstance(expected[target], str) else json.loads(raw)
            require(actual == expected[target], f"CLI and V1 differ for {target}")
        require(visit("warm") == expected and stats["warm"]["plan_reused"], "no reuse")
        visit("root_b", library_roots=[ALT], root=ALT, y=REVERSED)
        (work/ALT/MEMBER).write_text(ADAPTER)
        shifted = visit("same_text", library_roots=[ALT], root=ALT)
        require(shifted["source-graph"] != expected["source-graph"], "stale origin")
        (work/ALT/MEMBER).write_text(SWAP)
        # Plausible adjacent names must not enable implicit imports.
        (work/"scope").symlink_to(f"{LIB}/scope", target_is_directory=True)
        (work/"flow").symlink_to(PKG, target_is_directory=True)
        visit("no_root", library_roots=[], error="E_IMPORT")
        visit("default", library_roots=None, error="E_IMPORT")
        for i, order in enumerate(([ALT, LIB], [LIB, ALT])):
            visit(f"ambiguous_{i}", library_roots=order, error="E_LIBRARY")
            require(visit(f"exact_{i}", library_roots=order,
                          libraries={"scope.io": f"{LIB}/{INDEX}"}) == expected, "exact priority")
        require(visit("duplicate", library_roots=[LIB, "./"+LIB, ROOT]) == expected, "duplicate")
        visit("no_package", extensions=None, extension_lock=None, emit=["sv"], error="E_IMPORT")
        (work/"scope").unlink()
        (work/"flow").unlink()
        visit("override_export", libraries={"flow.logic": f"{LIB}/{INDEX}"}, error="E_EXTENSION")
        visit("add_capture", capture=True, error="E_REQUEST")
        require(visit("clear") == expected, "request changed subsequent selection")
        scratch = {str(work/ROOT/INDEX): LIBRARY, str(work/ROOT/MEMBER): SWAP}
        visit("virtual", overlays=scratch, library_roots=[ROOT], root=ROOT, y=REVERSED)
        visit("virtual_collision", overlays=scratch, library_roots=[LIB, ROOT], error="E_LIBRARY")
        visit("virtual_removed", library_roots=[ROOT], error="E_IMPORT")
        link = work/ROOT/INDEX
        link.parent.mkdir()
        link.symlink_to("missing.xdl")
        visit("dangling", library_roots=[LIB, ROOT], error="E_IO")
        link.unlink()
        require(visit("link_removed", library_roots=[LIB, ROOT]) == expected, "stale invalid link")
        visit("overlay", overlays={str(work/LIB/MEMBER): SWAP}, y=REVERSED)
        visit("missing_leaf", overlays={str(work/LIB/INDEX): LIBRARY.replace("Adapter.xdl", "Missing.xdl")},
              error="E_IO")
        visit("changed_dep", overlays={str(work/DEP/"Buffer.xdl"): BUFFER.replace("= d", "= !d")},
              error="E_CHANGED")
        require(visit("restored") == expected, "overlay persisted")

        # Same spelling and mtime, different module. The package lock does not
        # cover ordinary user files. Their current text must still drive outputs.
        path = work/LIB/MEMBER
        before = path.stat()
        path.write_text(SWAP)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        visit("same_mtime", y=REVERSED)
        path.write_text(ADAPTER)
        require(visit("source_back") == expected, "stale user source")

        alias = work/"private.xdl"
        alias.hardlink_to(work/DEP/"entry.xdl")
        override = {str(work/"Panel.xdl"): 'import T from "private.xdl"\n'+TOP}
        visit("alias", overlays=override, error="E_REQUEST")
        alias.unlink()
        private = {str(work/"Panel.xdl"): "import tone.impl as T\n"+TOP}
        visit("transitive", overlays=private, error="E_EXTENSION")
        visit("promoted_old_lock", extensions=[PKG, DEP], overlays=private, error="E_LOCK")
        both = run(compiler, work, "--extension", PKG, "--extension", DEP, "--emit", "extension-lock")
        (work/LOCK).write_text(both)
        visit("promoted", extensions=[DEP, PKG], overlays=private)
        (work/LOCK).write_text(original)
        visit("demoted", overlays=private, error="E_EXTENSION")
        require(visit("scope_back") == expected, "stale permissions")

        # The package declaration, physical model and dependency are independent
        # inputs to the lock even when only XDL behavior is requested.
        for name, changed, key in (
            ("unused_model", MODEL+"\n", f"{PKG}/PickCell.v"),
            ("metadata", PACKAGE.replace("1.0.0", "1.0.1"), f"{PKG}/package.toml"),
            ("logic", BUFFER.replace("= d", "= !d"), f"{DEP}/Buffer.xdl"),
        ):
            (work/key).write_text(changed)
            visit(f"{name}_locked", error="E_LOCK")
            fresh_lock = lock(compiler, work)
            require(fresh_lock != original, key)
            outputs = visit(f"{name}_unlocked", y=[1, 0, 0, 0] if name == "logic" else ORIGINAL)
            for target in ("sv", "v", "gates", "rtlil"):
                require((outputs[target] == expected[target]) == (name != "logic"),
                        (name, target, "wrong output change"))
            (work/key).write_text(inputs()[key])
            visit(f"{name}_stale", error="E_LOCK")
            (work/LOCK).write_text(original)
            require(visit(f"{name}_back") == expected, f"{name} drift")

        # A freshly serialized equivalent lock in Python's ASCII form is legal.
        encoded = json.dumps(json.loads(original), sort_keys=True, indent=2)+"\n"
        (work/LOCK).write_text(encoded.replace("\n", "\r\n"))
        require(visit("escaped") == expected, "ASCII-escaped CRLF lock")
        (work/LOCK).write_text('{"roots":{},'+original[1:])
        visit("repeated_key", error="E_LOCK")
        (work/LOCK).unlink()
        visit("no_lock_file", error="E_LOCK")
        (work/LOCK).write_text(original)
        require(visit("final") == expected, "lock recovery")
    return stats
