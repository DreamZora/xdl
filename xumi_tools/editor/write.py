"""Validate both layouts through the editor workspace before replacing one file."""
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile

from .diagnostics import Workspace
from .session import CompilerSession
from .syntax import format_text, header
from .text import Document


def _validate(path, text, compiler, project, libraries):
    if project and path in project.images.values():
        raise ValueError(f"{path}: refusing to format an initialization image")
    docs = {path: Document(path.as_uri(), 1, text)}
    workspace = Workspace(project, docs, libraries)
    root = project.source if project else path
    members = workspace.groups().get(root, set())
    if path not in members:
        raise ValueError(f"{path}: not a member of the selected project")
    module = path if path.suffix == ".xum" and header(text).kind != "library" else None
    issue = workspace.check(CompilerSession(compiler), root, members, require_module=module)
    if issue:
        source, diagnostic, _ = issue
        start = diagnostic["range"]["start"]
        raise ValueError(f"{source}:{start['line']+1}:{start['character']+1}: "
                         f"{diagnostic['code']}: {diagnostic['message']}")


def _identity(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"{path}: --write needs a regular file without links")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)


def write_source(file, compiler, project=None, libraries=None):
    """Write only the named source. Dependencies and the project lock stay untouched."""
    path = Path(file)
    if path.suffix not in {".xum", ".xumt"}:
        raise ValueError("--write needs a named .xum or .xumt source")
    if path.suffix == ".xumt" and not project:
        raise ValueError("writing timing constraints requires --project")
    path = path.parent.resolve(strict=True) / path.name
    original = _identity(path)
    text = path.read_bytes().decode("utf-8")
    formatted = format_text(text)
    _validate(path, text, compiler, project, libraries)
    if formatted == text:
        return
    if format_text(formatted) != formatted:
        raise ValueError("layout is not idempotent")
    _validate(path, formatted, compiler, project, libraries)
    if not original[-1] & 0o222 or not os.access(path, os.W_OK):
        raise ValueError(f"{path}: read-only source")
    # Same directory keeps the final rename on the original file system.
    temp = NamedTemporaryFile(dir=path.parent, prefix=".xumi-fmt-", delete=False)
    try:
        with temp:
            temp.write(formatted.encode("utf-8"))
            temp.flush()
            os.fsync(temp.fileno())
        os.chmod(temp.name, original[-1] & 0o777)
        if _identity(path) != original or path.read_bytes() != text.encode("utf-8"):
            raise ValueError(f"{path}: source changed while formatting")
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
