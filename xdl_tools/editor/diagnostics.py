"""Check a single coherent snapshot with the caller-selected Rust compiler."""

import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .text import Document, line_range


def _run(compiler, project, texts):
    # Never pass editor-controlled names as paths or options. No simulation,
    # build hooks, scripts or target tools are part of a check request.
    with TemporaryDirectory(prefix="xdl-editor-") as scratch:
        names = {}
        for i, (path, text) in enumerate(texts.items()):
            name = f"xdl-buffer-{i}{path.suffix}"
            (Path(scratch) / name).write_bytes(text.encode("utf-8"))
            names[path] = name
        request = {"version": 1, "top": next(iter(names.values()))}
        if project:
            request.update(libs=[names[p] for p in project.libs],
                           timing=[names[p] for p in project.timing], params=project.params)
        proc = subprocess.run([compiler, "--session-v1"], cwd=scratch, timeout=10,
                              input=(json.dumps(request) + "\n").encode(), capture_output=True)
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
        path = paths[location["file"]]
        row = location["line"] - 1
        line = texts[path].split("\n")[row].removesuffix("\r")
        return path, line_range(row, line, location["column"] - 1, location["end_column"] - 1)

    path, span = locate(diag["primary"]) if diag["primary"] else (
        next(iter(names)), line_range(0, "", 0, 0))
    # Cross-instance diagnostics may embed source paths in the prose too.
    message = re.sub(r"\bxdl-buffer-\d+\.xdlt?\b",
                     lambda match: str(paths.get(match[0], match[0])), diag["message"])
    if diag["instance"] and diag["instance"] not in message:
        message = f"{diag['instance']} — {message}"
    item = {"source": "xdl", "severity": 1, "code": diag["code"], "message": message,
            "range": span, "data": {"instance": diag["instance"], "params": diag["params"]}}
    related = locate(diag["secondary"]) if diag["secondary"] else None
    return path, item, related


def check(compiler: Path, project, docs: dict[Path, Document], changed: Path):
    """Return the first error. Missing inputs and tool failures must not look clean."""
    try:
        files = (project.source, *project.libs, *project.timing) if project else (changed,)
        texts = {p: docs[p].text if p in docs else p.read_bytes().decode("utf-8") for p in files}
        return _run(compiler, project, texts)
    except (OSError, subprocess.TimeoutExpired, KeyError, TypeError, IndexError, ValueError) as exc:
        return changed, {"source": "xdl-editor", "severity": 1, "code": "E_EDITOR_CHECK",
                         "message": str(exc), "range": line_range(0, "", 0, 0)}, None
