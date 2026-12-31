"""Check live source groups with the caller-selected Rust compiler."""

from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..ir import hierarchy
from ..notices import parameter_notices
from .session import CompilerSession
from .syntax import header
from .text import Document, end_position, line_range


class Workspace:
    """One edit snapshot. Python tracks when to refresh, Rust resolves names."""

    def __init__(self, project, docs: dict[Path, Document], libraries=None):
        self.project = project
        self.docs = docs
        self.libraries = libraries or {}
        self.images = set(project.images.values()) if project else set()
        self.texts = {path: doc.text for path, doc in docs.items()}
        self.headers = {}
        self.references = {}

    def text(self, path):
        if path not in self.texts:
            if not path.is_file():
                raise ValueError(f"missing source file: {path}")
            self.texts[path] = path.read_bytes().decode("utf-8")
        return self.texts[path]

    def _closure(self, roots, libraries, directories=()):
        pending = list(roots)
        seen = set()
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            if path in self.images or path.suffix != ".xum":
                continue
            try:
                if path not in self.headers:
                    self.headers[path] = header(self.text(path))
                for ref in self.headers[path].references:
                    if not ref.logical:
                        candidates = [(path.parent / ref.target).resolve()]
                    elif ref.target in libraries:
                        candidates = [libraries[ref.target]]
                    else:
                        # Track every live candidate for didOpen/didClose, even
                        # one that exists only in memory. Rust decides ambiguity.
                        suffix = ref.target.replace(".", "/") + ".xum"
                        paths = (base / suffix for base in directories)
                        candidates = [p for p in paths if p in self.docs or p.is_file()]
                    for member in candidates:
                        self.references[path, member] = ref.position
                        pending.append(member)
            except (OSError, ValueError, RuntimeError):
                # Keep the path in the group. The compiler must still report
                # missing/invalid imports and the next edit may repair them.
                continue
        return seen

    def _local(self, unit):
        if unit is self.project:
            return unit.local_libraries | self.libraries
        return unit.local_libraries

    def groups(self):
        """Check children in their importing scope, including private members."""
        project = self.project
        members = set()
        if project:
            # A shared leaf can have different candidates in each package.
            for unit in project.units().values():
                members.update(self._closure((unit.source, *unit.local_libs),
                                             self._local(unit), unit.library_roots))
            members.update(project.timing)
            members.update(self.images)
        groups = {p: self._closure([p], self.libraries) for p in sorted(self.docs.keys() - members)}
        # Closures already include indirect dependencies. A cycle still gets
        # one root so the compiler can diagnose it.
        for root in list(groups):
            if root in groups:
                for member in groups[root] - {root}:
                    groups.pop(member, None)
        if self.docs.keys() & members:
            groups[project.source] = members
        return groups

    def _image_alias(self, members):
        """An edit-time rename can introduce a hard link after manifest resolution."""
        sources = {p for unit in self.project.units().values() for p in unit.non_images()}
        sources.update(members - self.images)
        sources.update(member for source, member in self.references if source in members)
        seen = {}
        for path in [*sorted(sources), *sorted(self.images)]:
            try:
                info = path.stat()
            except OSError:
                continue  # V1 checks availability against open buffers and disk.
            key = info.st_dev, info.st_ino
            if path in self.images and key in seen:
                return path, {"source": "xumi-editor", "severity": 1, "code": "E_IMAGE",
                              "message": f"{path} aliases input {seen[key]}",
                              "range": line_range(0, "", 0, 0)}, None
            seen[key] = path

    def check(self, session: CompilerSession, root: Path, members: set[Path], *, require_module=None,
              navigation=None, notices=None, impact=None):
        project = self.project if self.project and root == self.project.source else None
        try:
            if project and self.images:
                alias = self._image_alias(members)
                if alias:
                    return alias
            with TemporaryDirectory(prefix="xumi-editor-") as scratch:
                buffers = Path(scratch).absolute() if session.mode != "process" else Path()
                request = {"version": 1}
                names = {}
                imports = any(p in self.headers and self.headers[p].kind in {"library", "import"}
                              for p in members)
                for i, path in enumerate(sorted(members)):
                    if path in self.images:
                        # V1 ignores overlays for data. A private per-request file
                        # holds the open buffer. Closed images keep native I/O errors.
                        if path in self.docs:
                            name = f"xumi-buffer-{i}.hex"
                            (Path(scratch) / name).write_bytes(self.texts[path].encode("utf-8"))
                            names[path] = str(buffers / name)
                        else:
                            names[path] = str(path)
                    elif (imports or (project and self.images) or navigation is not None
                          or impact is not None) and path.suffix == ".xum":
                        # Keep nested ../ references relative to the declaring file.
                        names[path] = str(path)
                        if path in self.docs:
                            request.setdefault("overlays", {})[str(path)] = self.texts[path]
                    else:
                        # V1 overlays apply only to source files. Snapshot timing
                        # and keep non-import projects compatible with older V1.
                        name = f"xumi-buffer-{i}{path.suffix}"
                        (Path(scratch) / name).write_bytes(self.text(path).encode("utf-8"))
                        names[path] = str(buffers / name)
                request["top"] = names[root]
                if project:
                    if not project.dependencies and project.library_roots:
                        request["library_roots"] = [str(p) for p in project.library_roots]
                    if self.images:
                        request["images"] = {key: names[p] for key, p in project.images.items()}
                    request.update(libs=[names[p] for p in project.libs],
                                   timing=[names[p] for p in project.timing], params=project.params)
                elif self.headers[root].kind == "library":
                    _probe_library(request, root, self.headers[root].name)
                bindings = project.libraries | self.libraries if project else self.libraries
                selected = {}
                if imports and project and project.dependencies:
                    error = self._check_scopes(session, scratch, names, request, bindings, selected)
                    if error:
                        return error
                if imports and bindings:
                    request["libraries"] = {key: str(path) for key, path in bindings.items()}
                # A successful root check may have read only the header of an
                # unused module. File replacement requires an elaborated body.
                if navigation is not None:
                    request["emit"] = ["ir", "sources"]
                elif require_module:
                    request["emit"] = ["ir"]
                reply = session.run(scratch, request)
                result = self._diagnostic(reply, project, root, names, request["top"],
                                          require_module=require_module, navigation=navigation)
                if impact is not None and not result:
                    # Capture the actual edit, not a later check that would hit
                    # the cache even for a module rebuilt by this notification.
                    impact.update(rebuilt=reply["rebuilt"], reused=reply["reused"],
                                  timingRebound=reply["timing_rebound"],
                                  libraries=request.get("libraries", {}),
                                  roots=request.get("library_roots", []))
                # Only the actual linked design determines verification coverage.
                # Import and image probes can use unrelated default parameters.
                if result is None and notices is not None:
                    for notice in parameter_notices(reply):
                        diag = dict(notice, params=notice["parameters"], secondary=None,
                                    primary=dict(file=notice["source"], **notice["at"]))
                        notices.append(self._issue(diag, root, names, request["top"], severity=3))
                if result or not project or not self.images:
                    return result
                # Check the linked design first so malformed words preserve the
                # caller's real instance path. Then exclude parent/sibling images.
                for unit in project.units().values():
                    if unit.images == project.images:
                        continue
                    linked = unit.libraries
                    for name in unit.units():
                        linked.update(selected.get(name, {}))
                    probe = dict(version=1, top=names[unit.source], params=unit.params,
                                 libs=[names[p] for p in unit.libs],
                                 libraries={k: str(v) for k, v in linked.items()},
                                 images={k: names[p] for k, p in unit.images.items()},
                                 overlays=request.get("overlays", {}))
                    reply = session.run(scratch, probe)
                    result = self._diagnostic(reply, unit, unit.source, names, probe["top"])
                    if result:
                        item = result[1]
                        item["message"] = f"{unit.manifest} — {item['message']}"
                        return result
                return None
        except (OSError, subprocess.TimeoutExpired, KeyError, TypeError, IndexError,
                AttributeError, RecursionError, ValueError) as exc:
            session.close(abort=True)
            return root, {"source": "xumi-editor", "severity": 1, "code": "E_EDITOR_CHECK",
                          "message": str(exc), "range": line_range(0, "", 0, 0)}, None

    def _check_scopes(self, session, scratch, names, request, bindings, selected):
        """Have Rust resolve each local import graph before linking exact identities.

        A synthetic top indexes the package without elaborating any instances
        that would need a sibling package. A scope with no roots must also be
        checked if another scope might accidentally supply a missing key.
        """
        units = self.project.units()
        rooted = any(u.library_roots for u in units.values())
        for unit in units.values():
            local = self._local(unit)
            if not rooted and local == bindings:
                continue
            module = f"EditorScope{uuid4().hex}"
            top = str(Path(scratch) / f"{module}.xum")
            source = f"module {module}(in d: bit, out q: bit) {{ drive q = d }}"
            probe = {
                "version": 1, "top": top,
                "libs": [names[p] for p in (unit.source, *unit.local_libs)],
                "overlays": {**request.get("overlays", {}), top: source},
                "libraries": {k: str(v) for k, v in local.items()},
            }
            inventory = None
            if unit.library_roots:
                probe["library_roots"] = [str(p) for p in unit.library_roots]
                probe["emit"] = ["sources"]
                inventory = {}
            result = session.run(scratch, probe)
            error = self._diagnostic(result, None, self.project.source, names, top,
                                     inventory=inventory)
            if error:
                item = error[1]
                if item["code"] in ("E_IMPORT", "E_LIBRARY"):
                    reason = item["message"].partition(". Supply --library")[0]
                    item["message"] = f"{unit.manifest} [libraries] — {reason}"
                return error
            if inventory is None:
                continue
            if inventory["format"] != "xumi-sources-v1":
                raise ValueError("expected Xumi source inventory v1")
            selected[unit.name] = {}
            for row in inventory.get("bindings", ()):
                key, path = row["key"], Path(row["path"])
                other = bindings.setdefault(key, path)
                if other != path:
                    caller = Path(row["source"])
                    line, start = row["line"] - 1, row["column"] - 1
                    text = self.text(caller).split("\n")[line]
                    # The compiler returns a canonical key. Use the original
                    # spelling for ranges such as "import basic . ops".
                    hint = self.references.get((caller, path))
                    end = hint[2] if hint and hint[:2] == (line, start) else start + len(key)
                    span = line_range(line, text, start, end)
                    return caller, {"source": "xumi-editor", "severity": 1, "code": "E_LIBRARY",
                                    "message": f"{unit.manifest}: conflicting library {key}: "
                                               f"{other} and {path}", "range": span}, None
                selected[unit.name][key] = path

    def _diagnostic(self, reply, project, root, names, top, *, require_module=None, navigation=None,
                    inventory=None):
        if reply["ok"]:
            outputs = reply["artifacts"]
            expected = set()
            if require_module or navigation is not None:
                expected.add("ir")
            if inventory is not None or navigation is not None:
                expected.add("sources")
            if not isinstance(reply["top"], str) or not isinstance(outputs, dict) or set(outputs) != expected:
                raise ValueError("invalid check result")
            if navigation is not None:
                if not all(isinstance(outputs[key], dict) for key in ("ir", "sources")):
                    raise ValueError("invalid navigation artifacts")
                navigation.update(outputs)
            if inventory is not None:
                inventory.update(outputs["sources"])
            if require_module:
                _, definitions = hierarchy(outputs["ir"])
                if not any(unit["source"] == names[require_module] for unit in definitions.values()):
                    raise ValueError(f"{require_module}: module body not checked by this top")
            if project and reply["top"] != project.top:
                raise ValueError(f"expected top {project.top}, got {reply['top']}")
            return None
        return self._issue(reply["diagnostic"], root, names, top, severity=1)

    def _issue(self, diag, root, names, top, *, severity):
        paths = {name: path for path, name in names.items()}

        def locate(location):
            if not location or (location["file"] == top and top != names[root]):
                return root, line_range(0, "", 0, 0)
            file = location["file"]
            path = paths[file] if file in paths else Path(file).resolve()
            if path in self.images and diag["code"] == "E_IMAGE":
                self.text(path)
            if path not in self.texts:
                return path, line_range(0, "", 0, 0)
            row = location["line"] - 1
            lines = self.texts[path].split("\n")
            if row >= len(lines):
                # A short image can report line N+1 even without a final LF.
                end = end_position(self.texts[path])
                return path, {"start": end, "end": end}
            line = lines[row].removesuffix("\r")
            return path, line_range(row, line, location["column"] - 1, location["end_column"] - 1)

        path, span = locate(diag["primary"])
        message = diag["message"]
        if "xumi-buffer-" in message:
            for name, original in paths.items():
                if Path(name).name.startswith("xumi-buffer-") and Path(name).is_absolute():
                    message = message.replace(name, str(original))
        message = re.sub(r"\bxumi-buffer-\d+\.(?:xumt?|hex)\b",
                         lambda match: str(paths.get(match[0], match[0])), message)
        if top != names[root]:
            message = message.replace(top, str(root))
        if diag["instance"] and diag["instance"] not in message:
            message = f"{diag['instance']} — {message}"
        item = {"source": "xumi", "severity": severity, "code": diag["code"], "message": message,
                "range": span, "data": {"instance": diag["instance"], "params": diag["params"]}}
        related = locate(diag["secondary"]) if diag["secondary"] else None
        # A nonexistent file has no editable location. Point at its import
        # in a referring document belonging to this caller.
        if diag["code"] == "E_IO" and path not in self.texts:
            for source in sorted(names):
                if (source, path) in self.references:
                    row, start, end = self.references[source, path]
                    line = self.texts[source].split("\n")[row]
                    item["range"] = line_range(row, line, start, end)
                    return source, item, (path, span)
        return path, item, related


def _probe_library(request, root, name):
    """A library needs an importing module. This caller only exists in memory."""
    if any(ch in root.name for ch in '"\\:') or not root.name.isprintable():
        raise ValueError("library filename cannot be quoted as a Xumi import")
    probe = str(root.with_name(f".xumi-editor-{uuid4().hex}.xum"))
    request["top"] = probe
    request["overlays"][probe] = (
        f'import {name or "EditorLibrary"} from "{root.name}"\n'
        'module EditorCheck(in x: bit, out q: bit) { drive q = x }\n')
