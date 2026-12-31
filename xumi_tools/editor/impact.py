"""Compare a pinned, checked LSP snapshot with the current unsaved design."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..project import resolve
from .diagnostics import Workspace
from .rename import Stale
from .text import line_range

PIN = "xumi/hardwareBaseline"
DIFF = "xumi/hardwareDiff"


def _versions(server, members):
    return {server.uri(p): server.docs[p].version for p in sorted(members) if p in server.docs}


def _disk(paths):
    return {p: p.read_bytes() if p.exists() else None for p in paths}


def _inputs(server, members, disk):
    return {p: server.docs[p].text.encode("utf-8") if p in server.docs else disk[p]
            for p in members}


def _arguments(folder, root, inputs, project, info):
    """Mirror only the compiler's declared inputs, preserving relative imports."""
    def copy(path):
        return folder / Path(path).relative_to("/")

    for path, content in sorted(inputs.items()):
        dest = copy(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    args = []
    if project:
        for key, n in project.params.items():
            args += ["-P", f"{key}={n}"]
        for flag, paths in (("--lib", project.libs), ("--timing", project.timing)):
            for path in paths:
                args += [flag, copy(path)]
        for key, path in project.images.items():
            args += ["--image", f"{key}={copy(path)}"]
    for key, path in info["libraries"].items():
        args += ["--library", f"{key}={copy(path)}"]
    for path in info["roots"]:
        copy(path).mkdir(exist_ok=True, parents=True)
        args += ["--library-root", copy(path)]
    return copy(root), args


def _locations(server, report, side, folder, inputs):
    """Compiler columns are Unicode scalars. Editors expect UTF-16 code units."""
    lines = {}
    for change in report["changes"]:
        value = change[side]
        if value is None:
            continue
        path = Path("/") / Path(value["source"]).relative_to(folder)
        if path not in lines:
            lines[path] = inputs[path].decode("utf-8").split("\n")
        row, col = value["line"] - 1, value["column"] - 1
        line = lines[path][row].removesuffix("\r")
        end = value.get("end_column", col + 2) - 1
        value.update(source=str(path),
                     location=dict(uri=server.uri(path), range=line_range(row, line, col, end)))


class Baseline:
    """One explicit baseline per server. No work on ordinary unpinned edits."""
    def __init__(self, server, focus):
        ws = Workspace(server.project, server.docs, server.libraries)
        groups = ws.groups()
        roots = [root for root, members in groups.items() if focus in members]
        if len(roots) != 1 or ws.headers[roots[0]].kind == "library":
            raise ValueError("select a document in exactly one checked design")
        self.root = roots[0]
        self.members = groups[self.root]
        self.project = server.project if server.project and self.root == server.project.source else None
        tracked = set(self.members)
        if self.project:
            if resolve(self.project.manifest) != self.project:
                raise Stale("project changed; reopen the workspace")
            tracked.add(self.project.lockfile)
            tracked.update(unit.manifest for unit in self.project.units().values())
        self.disk = _disk(tracked)
        self.initial = {}
        notices = []
        issue = ws.check(server.session, self.root, self.members, notices=notices, impact=self.initial)
        if issue:
            path, diag, _ = issue
            raise ValueError(f"{path}: {diag['code']}: {diag['message']}")
        self.guard(server)
        self.inputs = _inputs(server, self.members, self.disk)
        self.token = uuid4().hex
        self.versions = _versions(server, self.members)
        # Disk-only dependencies may have been repaired since the last
        # didChange. Never pair the new baseline with stale editor issues.
        self.live = self.initial, [server.diagnostic(*item) for item in notices]

    def guard(self, server, *, invalid=False):
        if _disk(self.disk) != self.disk:
            raise Stale("disk inputs changed; pin a new hardware baseline")
        # New or removed library candidates can change resolution without an
        # edit to any file in the original closure.
        if not invalid and Workspace(server.project, server.docs, server.libraries).groups().get(self.root) != self.members:
            raise Stale("source set changed; pin a new hardware baseline")

    def compare(self, server):
        header = dict(baseline=self.token, root=server.uri(self.root),
                      baselineVersions=self.versions, versions=_versions(server, self.members))
        info, checked = self.live
        issues = [dict(uri=server.uri(p), diagnostic=diag) for p, diag in checked]
        invalid = any(item["diagnostic"]["severity"] == 1 for item in issues)
        self.guard(server, invalid=invalid)
        if invalid:
            return dict(header, status="invalid", diagnostics=issues)
        inputs = _inputs(server, self.members, self.disk)
        with TemporaryDirectory(prefix="xumi-diff-") as scratch:
            old, new = Path(scratch) / "old", Path(scratch) / "new"
            before, lhs = _arguments(old, self.root, self.inputs, self.project, self.initial)
            after, rhs = _arguments(new, self.root, inputs, self.project, info)
            command = [server.compiler, "diff", before, after, "--json", "--old", *lhs, "--new", *rhs]
            proc = subprocess.run(command, capture_output=True, timeout=server.session.timeout)
            self.guard(server)
            if proc.returncode:
                message = proc.stderr.decode("utf-8", "replace")
                raise ValueError(message.replace(str(old), "").replace(str(new), "").strip())
            report = json.loads(proc.stdout)
            if report.get("format") != "xumi-diff-v1":
                raise ValueError("expected xumi-diff-v1")
            _locations(server, report, "old", old, self.inputs)
            _locations(server, report, "new", new, inputs)
        edit = {k: info[k] for k in ("rebuilt", "reused", "timingRebound")}
        return dict(header, status="ok", diff=report, diagnostics=issues, edit=edit)


def hardware(server, method, path, params):
    version = params["textDocument"].get("version")
    if type(version) is not int or version != server.docs[path].version:
        raise Stale("expected the current document version")
    if method == PIN:
        pinned = Baseline(server, path)
        server.baseline = pinned
        return dict(baseline=pinned.token, root=server.uri(pinned.root), versions=pinned.versions)
    pinned = server.baseline
    if not pinned or path not in pinned.members or params.get("baseline") != pinned.token:
        raise Stale("missing or stale hardware baseline")
    return pinned.compare(server)
