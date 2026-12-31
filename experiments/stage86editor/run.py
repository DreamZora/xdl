"""Run two actual editor modes, V1 overlays, saved V1 and fresh package builds."""
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import shutil
import signal
from tempfile import TemporaryDirectory

from xumi_tools.coverage import decode, require
from xumi_tools.project import ProjectError, build, digest
from ..editor.test_server import LspClient
from ..stage74edits.measure import finish, launch, timeout
from ..stage86accept.__main__ import tools
from ..stage86edits import CACHE, wire
from ..stage86edits.measure import exchange
from ..stage86projects.__main__ import session_request
from ..stage90editor.test_packages import Packages
from ..stage90reuse import tree
from ..stage90resident import fingerprint
from . import (IO, LEAF, MOVE, OPEN, ORIGINAL, PIPE, RELAXED, SCOPE, TOP, expected_trace, fault,
               source_id, steps, vectors, verify_diagnostic, verify_notices)


class Editor(LspClient):
    def begin(self, stack, exe, mode):
        self.setUp()
        stack.callback(self.doCleanups)
        shutil.copytree(PIPE, self.root, dirs_exist_ok=True)
        self.top = self.root / TOP
        self.mode = mode
        self.child = None
        self.exe = exe
        self.start("--project", self.root / "xdl.toml", "--compiler-session", mode, compiler=exe)

    def update(self, path, text, version):
        uri = (self.root / path).as_uri()
        if version == 1:
            self.open(uri, text)
        else:
            self.change(uri, version, dict(text=text))
        notices = Packages.refresh(self)
        # Strip only our own URI and filesystem prefixes before comparing services.
        require(all(k.startswith(self.root.as_uri() + "/") and k == v["uri"]
                    for k, v in notices.items()), "wrong publication URI")
        raw = json.dumps(notices, ensure_ascii=False)
        result = json.loads(raw.replace(self.root.as_uri() + "/", "").replace(str(self.root) + "/", ""))
        pid = self.proc.pid
        children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
        if self.mode == "persistent":
            child, = children
            require(self.child in (None, child) and Path(f"/proc/{child}/exe").samefile(self.exe),
                    "compiler was replaced")
            self.child = child
        else:
            require(not children, "unexpected resident child")
        require(tree(self.root) == tree(PIPE), "editor wrote to disk")
        return result


def project(root, exe, leaf, issue, reply):
    """Check the old lock before attempting a new lock in this disposable copy only."""
    path, lock = root / "xdl.toml", root / "xdl.lock"
    original = lock.read_bytes()
    expected = issue[0] if issue else None
    guard = "E_LOCK" if leaf not in (ORIGINAL, SCOPE) else expected
    try:
        saved = build(path, exe, locked=True)
    except ProjectError as exc:
        require(exc.code == guard and lock.read_bytes() == original, ("old lock", exc))
        if guard == "E_LOCK":
            detail = ["bindings"] if leaf.startswith(MOVE) else ["sha256", LEAF]
            require(exc.context["changed"] == ["packages", "high", *detail], exc)
    else:
        require(guard is None, "changed package accepted by old lock")
    if guard:
        try:
            saved = build(path, exe, write_lock=True)
        except ProjectError as exc:
            require(exc.code == expected and lock.read_bytes() == original, ("lock update", exc))
            if leaf == SCOPE:
                require("Upper.xdl" in str(exc) and "../lib/Leaf.xdl:1:8: E_IMPORT" in str(exc)
                        and "unbound library common.pack" in str(exc), exc)
                return dict(guard=guard, rejection=str(exc), lock=digest(lock))
            local = exc.context["diagnostic"]
            top = reply["diagnostic"]
            # The high package is built first, while PipeAdd instantiates narrow first.
            unit = "@root" if issue[1] == IO else "high"
            normalized = json.dumps(local).replace("../", "").replace("Upper.op.", "PipeAdd.narrow.op.")
            require(exc.context["unit"] == unit and json.loads(normalized) == top, exc)
            return dict(guard=guard, rejection=local, lock=digest(lock))
        require(saved == build(path, exe, locked=True), "relocked project differs")
    require(saved.report["compiler_sha256"] == digest(exe), "wrong project compiler")
    require(not issue and all(saved.artifacts[k] == reply["artifacts"][k]
                              for k in ("ir", "sv", "v", "timing")), "cold project mismatch")
    packages = decode(lock.read_bytes())["packages"]
    require(set(packages) == {"high", "low"} and all(
        pkg["sha256"][LEAF] == digest(root / LEAF) and not pkg["imports"][LEAF]["public"]
        for pkg in packages.values()), "package did not lock the private source")
    return dict(guard=guard, lock=digest(lock))


def outputs(reply, cold, root, leaf, timing):
    def common(row):
        return {k: v for k, v in row.items() if k not in CACHE}

    require(not cold["reused"] and not cold["plan_reused"] and cold["timing_rebound"]
            and len(cold["rebuilt"]) == 7, "not a cold build")
    require(reply["ok"] and common(reply) == common(cold)
            and reply["trace"] == expected_trace(leaf), "cold reply or event oracle differs")
    artifacts = reply["artifacts"]
    graph = artifacts["source-graph"]
    files = {k: v for k, v in tree(root, "*.xdl").items() if not k.startswith("alternate/")}
    require(len(files) == len(graph["files"]) == 11 and
            {f["path"]: f["sha256"] for f in graph["files"]} ==
            artifacts["netmap"]["sources"] == files, "source snapshot differs")
    member, = (row for row in graph["files"] if row["path"] == LEAF)
    require(not member["public"] and member["owner"] == "lib/math.xdl" and
            member["key"] == "common.math", "leaf visibility changed")
    bindings = [(r["source"], r["local"], r["path"]) for r in graph["bindings"]]
    expected = [(TOP, "Pack", "lib/pack.xdl"), ("high/Upper.xdl", "math", "lib/math.xdl"),
                (LEAF, "Ops", "normal/ops.xdl"), ("low/Lower.xdl", "Calc", "lib/math.xdl")]
    if leaf == SCOPE:
        expected.append((LEAF, "Hidden", "lib/pack.xdl"))
    require(sorted(bindings) == sorted(expected), "missing or wrong binding")
    budgets = artifacts["timing"]["io_budgets"]
    require({r["port"]: r["max_ns"] for r in budgets} ==
            dict(lhs="1/5", rhs="1/5", sum="1/4" if timing == RELAXED else "3/20")
            and artifacts["timing"]["sta"] == "not_run", "output budget not rebound")
    return dict(artifacts={k: fingerprint(v) for k, v in artifacts.items()},
                trace=fingerprint(reply["trace"]), cache={k: reply[k] for k in CACHE})


def replay(exe, hot, base, request, name, leaf, timing, notices):
    issue = fault(leaf, timing)
    payload = b"".join(wire(row) for row in vectors(leaf))
    (base / IO).write_text(timing)
    (base / "events.jsonl").write_bytes(payload)
    overlays = {str(base / p): leaf if p == LEAF else (base / p).read_text()
                for p in OPEN if p != IO}
    raw = exchange(hot, wire(dict(request, overlays=overlays)))
    with TemporaryDirectory() as tmp:
        root = shutil.copytree(PIPE, Path(tmp) / "saved")
        (root / LEAF).write_text(leaf)
        (root / IO).write_text(timing)
        (root / "events.jsonl").write_bytes(payload)
        with launch(exe, root) as proc:
            fresh = exchange(proc, wire(request))
            finish(proc, issue is not None and leaf != SCOPE)
        reply, cold = decode(raw), decode(fresh)
        row = dict(name=name, inputs=source_id(leaf, timing), notices=notices,
                   live=sha256(raw).hexdigest(), saved=sha256(fresh).hexdigest())
        if issue and leaf != SCOPE:
            require(not reply["ok"] and raw == fresh and "artifacts" not in reply, name)
            verify_diagnostic(reply["diagnostic"], notices, issue)
            row["error"] = reply["diagnostic"]
        else:
            row.update(outputs(reply, cold, root, leaf, timing))
        row["project"] = project(root, exe, leaf, issue, reply)
        return row


def run(exe):
    program = digest(exe)
    with ExitStack() as stack:
        editors = [Editor(), Editor()]
        for editor, mode in zip(editors, ("persistent", "process"), strict=True):
            editor.begin(stack, exe, mode)

        def update(path, text, versions, issue):
            left, right = [c.update(path, text, versions[path]) for c in editors]
            require(left == right, "editor modes disagree")
            verify_notices(left, versions, issue)
            return left

        opened = {}
        for path in OPEN:
            opened[path] = 1
            notices = update(path, (PIPE / path).read_text(), opened, None)
        base = shutil.copytree(PIPE, Path(stack.enter_context(TemporaryDirectory())) / "live")
        request = session_request(base, exe)
        del request["sim"]
        request.update(events="events.jsonl")
        request["emit"] += ["ir", "netmap"]
        stack.callback(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, timeout))
        hot = stack.enter_context(launch(exe, base))
        history = []
        for name, path, text, leaf, timing, versions in steps():
            if name != "initial":
                notices = update(path, text, versions, fault(leaf, timing))
            history.append(replay(exe, hot, base, request, name, leaf, timing, notices))
        finish(hot, True)
        for editor in editors:
            editor.shutdown()
            require(tree(editor.root) == tree(PIPE), "edited worktree")
        require(digest(exe) == program, "compiler changed")
    return dict(program=program, tools=tools(), sources=tree(PIPE), request=request, history=history)
