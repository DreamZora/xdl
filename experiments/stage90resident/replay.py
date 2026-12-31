"""Run unsaved overlays with a fresh compiler, and probe alternating projects in one PID."""
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.editor.session import CompilerSession
from ..stage86accept import HOLDOUT
from ..stage86projects import IMAGE
from ..stage86projects.frozen import LEAF, WORKSPACE
from ..stage86projects.__main__ import session_request
from ..stage90reuse import tree
from . import SWITCHES, TEXT, expected, fingerprint, vectors


class Project:
    def __init__(self, compiler, root, scratch):
        self.root = root
        self.scratch = scratch
        self.cold = CompilerSession(compiler)
        req = session_request(root, compiler)
        req.update(emit=["source-graph"], top=str(root / req["top"]))
        for key in ("libs", "timing"):
            req[key] = [str(root / path) for path in req[key]]
        for key in ("libraries", "images"):
            req[key] = {k: str(root / path) for k, path in req[key].items()}
        self.manifest = req
        self.files = {str(root / p): digest for p, digest in tree(root, "*.xdl").items()}

    def request(self, name):
        trace = self.scratch / f"{name}.jsonl"
        trace.write_text("".join(json.dumps(r) + "\n" for r in vectors(name)))
        expected(name)  # Prepare client-side expectations before the first edit.
        return dict(self.manifest, sim=str(trace))

    def verify(self, name, request, reply):
        require(reply["ok"] and reply["top"] == Path(request["top"]).stem,
                (name, reply.get("diagnostic")))
        graph = reply["artifacts"]["source-graph"]
        files = {**self.files, **{k: sha256(v.encode()).hexdigest()
                                 for k, v in request.get("overlays", {}).items()}}
        require(len(files) == len(graph["files"]) and
                {f["path"]: f["sha256"] for f in graph["files"]} == files, "stale source")
        require(len(request["libraries"]) == len(graph["bindings"]) and
                {r["key"]: r["path"] for r in graph["bindings"]} == request["libraries"],
                "stale bindings")
        require(reply["trace"] == expected(name), f"{name} first replay")
        return reply["trace"]


def switches(compiler):
    live = CompilerSession(compiler, "persistent")
    with TemporaryDirectory() as scratch:
        tmp = Path(scratch)
        a, b = [shutil.copytree(WORKSPACE, tmp / key) for key in "ab"]
        serial = shutil.copytree(HOLDOUT / "project", tmp / "s")
        (b / IMAGE).write_text((b / IMAGE).read_text().replace("20", "21"))
        projects = {p: Project(compiler, p, tmp) for p in (a, b, serial)}
        snapshot = {p: tree(p) for p in projects}
        log, pids = [], set()
        try:
            for name in SWITCHES:
                root = {"serial": serial, "other_image": b}.get(name, a)
                project = projects[root]
                req = project.request("original" if name in ("mismatch", "missing") else name)
                if name in ("mismatch", "strict_full", "missing"):
                    source = TEXT["leaf_error" if name == "missing" else "strict"]
                    req.update(overlays={str(a / LEAF): source})
                hot = live.run(tmp, req)
                pids.add(live._child.pid)
                cold = project.cold.run(tmp, req)
                if name in ("mismatch", "missing"):
                    require(hot == cold and not hot["ok"], "cold error differs")
                    d = hot["diagnostic"]
                    log.append(dict(name=name, code=d["code"], instance=d["instance"],
                                    primary=dict(d["primary"], file=str(
                                        Path(d["primary"]["file"]).relative_to(root))),
                                    event=d.get("event"), prefix=hot.get("trace")))
                else:
                    trace = project.verify(name, req, hot)
                    require(cold["ok"] and cold["trace"] == trace and
                            cold["artifacts"] == hot["artifacts"], "cold execution differs")
                    log.append(dict(name=name, samples=len(trace) - 1, trace=fingerprint(trace)))
            require(len(pids) == 1 and snapshot == {p: tree(p) for p in projects}, "switch")
        finally:
            live.close()
        return dict(pid=pids.pop(), log=log)
