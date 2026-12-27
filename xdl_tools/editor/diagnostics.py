"""Check live source groups with the caller-selected Rust compiler."""

import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from .syntax import header
from .text import Document, line_range


class Workspace:
    """One edit snapshot. Python tracks when to refresh, Rust resolves names."""

    def __init__(self, project, docs: dict[Path, Document]):
        self.project = project
        self.docs = docs
        self.texts = {path: doc.text for path, doc in docs.items()}
        self.headers = {}
        self.references = {}

    def text(self, path):
        if path not in self.texts:
            if not path.is_file():
                raise ValueError(f"missing source file: {path}")
            self.texts[path] = path.read_bytes().decode("utf-8")
        return self.texts[path]

    def _closure(self, roots):
        pending = list(roots)
        seen = set()
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            if path.suffix != ".xdl":
                continue
            try:
                if path not in self.headers:
                    self.headers[path] = header(self.text(path))
                for name, row, start in self.headers[path].paths:
                    member = (path.parent / name).resolve()
                    self.references[path, member] = row, start, start + len(name) + 2
                    pending.append(member)
            except (OSError, ValueError, RuntimeError):
                # Keep the path in the group. The compiler must still report
                # missing/invalid imports and the next edit may repair them.
                continue
        return seen

    def groups(self):
        """Check children in their importing scope, including private members."""
        project = self.project
        members = set()
        if project:
            members = self._closure((project.source, *project.libs, *project.timing))
        groups = {p: self._closure([p]) for p in sorted(self.docs.keys() - members)}
        # Closures already include indirect dependencies. A cycle still gets
        # one root so the compiler can diagnose it.
        for root in list(groups):
            if root in groups:
                for member in groups[root] - {root}:
                    groups.pop(member, None)
        if self.docs.keys() & members:
            groups[project.source] = members
        return groups

    def check(self, compiler: Path, root: Path, members: set[Path]):
        project = self.project if self.project and root == self.project.source else None
        try:
            with TemporaryDirectory(prefix="xdl-editor-") as scratch:
                request = {"version": 1}
                names = {}
                imports = any(p in self.headers and self.headers[p].kind in {"library", "import"}
                              for p in members)
                for i, path in enumerate(sorted(members)):
                    if imports and path.suffix == ".xdl":
                        # Keep nested ../ references relative to the declaring file.
                        names[path] = str(path)
                        if path in self.docs:
                            request.setdefault("overlays", {})[str(path)] = self.texts[path]
                    else:
                        # V1 overlays apply only to source files. Snapshot timing
                        # and keep non-import projects compatible with older V1.
                        name = f"xdl-buffer-{i}{path.suffix}"
                        (Path(scratch) / name).write_bytes(self.text(path).encode("utf-8"))
                        names[path] = name
                request["top"] = names[root]
                if project:
                    request.update(libs=[names[p] for p in project.libs],
                                   timing=[names[p] for p in project.timing], params=project.params)
                elif self.headers[root].kind == "library":
                    _probe_library(request, root, self.headers[root].name)
                proc = subprocess.run([compiler, "--session-v1"], cwd=scratch, timeout=10,
                                      input=(json.dumps(request) + "\n").encode(), capture_output=True)
            return self._diagnostic(proc, project, root, names, request["top"])
        except (OSError, subprocess.TimeoutExpired, KeyError, TypeError, IndexError, ValueError) as exc:
            return root, {"source": "xdl-editor", "severity": 1, "code": "E_EDITOR_CHECK",
                          "message": str(exc), "range": line_range(0, "", 0, 0)}, None

    def _diagnostic(self, proc, project, root, names, top):
        if proc.returncode not in (0, 1):
            raise ValueError(f"unexpected compiler exit {proc.returncode}")
        reply = json.loads(proc.stdout)
        if reply["version"] != 1 or reply["ok"] is not (proc.returncode == 0):
            raise ValueError("invalid compiler reply")
        if reply["ok"]:
            if not isinstance(reply["top"], str) or reply["artifacts"] != {}:
                raise ValueError("invalid check result")
            if project and reply["top"] != project.top:
                raise ValueError(f"expected top {project.top}, got {reply['top']}")
            return None
        diag = reply["diagnostic"]
        paths = {name: path for path, name in names.items()}

        def locate(location):
            if not location or (location["file"] == top and top != names[root]):
                return root, line_range(0, "", 0, 0)
            file = location["file"]
            path = paths[file] if file in paths else Path(file).resolve()
            if path not in self.texts:
                return path, line_range(0, "", 0, 0)
            row = location["line"] - 1
            line = self.texts[path].split("\n")[row].removesuffix("\r")
            return path, line_range(row, line, location["column"] - 1, location["end_column"] - 1)

        path, span = locate(diag["primary"])
        message = re.sub(r"\bxdl-buffer-\d+\.xdlt?\b",
                         lambda match: str(paths.get(match[0], match[0])), diag["message"])
        if top != names[root]:
            message = message.replace(top, str(root))
        if diag["instance"] and diag["instance"] not in message:
            message = f"{diag['instance']} — {message}"
        item = {"source": "xdl", "severity": 1, "code": diag["code"], "message": message,
                "range": span, "data": {"instance": diag["instance"], "params": diag["params"]}}
        related = locate(diag["secondary"]) if diag["secondary"] else None
        # A nonexistent file has no editable location. Point at its quoted
        # spelling in a referring document belonging to this caller.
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
        raise ValueError("library filename cannot be quoted as an XDL import")
    probe = str(root.with_name(f".xdl-editor-{uuid4().hex}.xdl"))
    request["top"] = probe
    request["overlays"][probe] = (
        f'import {name or "EditorLibrary"} from "{root.name}"\n'
        'module EditorCheck(in x: bit, out q: bit) { drive q = x }\n')
