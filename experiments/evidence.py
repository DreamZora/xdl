"""Read immutable experiment inputs from the repository that owns the tests."""
from contextlib import contextmanager
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re
import subprocess
import tarfile
from tempfile import TemporaryDirectory, TemporaryFile

ROOT = Path(__file__).resolve().parents[1]


def _git(revision, *paths, archive=None):
    if not re.fullmatch(r"[0-9a-f]{64}", revision):
        raise ValueError(f"expected a full Git commit, got {revision!r}")
    for path in paths:
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"expected a repository-relative path, got {path}")
    if archive is None:
        args = ["cat-file", "blob", f"{revision}:{paths[0].as_posix()}"]
    else:
        args = ["archive", "--format=tar", revision, "--", *paths]
    result = subprocess.run(["git", "--no-replace-objects", "--literal-pathspecs", *args],
                            cwd=ROOT, stdout=archive or subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        source = ", ".join(map(str, paths)) or "tree"
        raise RuntimeError(f"cannot read archived input {revision}:{source}; check Git history: "
                           f"{result.stderr.decode(errors='replace').strip()}")
    return result.stdout


@lru_cache(maxsize=128)
def read_bytes(revision, path):
    """Use a full commit and repository-relative path. Never substitute the working tree."""
    return _git(revision, Path(path))


def read_json(revision, path):
    """Return a fresh object: callers may normalize their copy for comparison."""
    raw = read_bytes(revision, path)
    return json.loads(gzip.decompress(raw) if Path(path).suffix == ".gz" else raw)


@contextmanager
def snapshot(revision, *paths):
    """Materialize related inputs at their original paths for one isolated replay."""
    with TemporaryDirectory(prefix="xumi-evidence-") as tmp:
        root = Path(tmp).resolve()
        with TemporaryFile() as stream:
            _git(revision, *map(Path, paths), archive=stream)
            stream.seek(0)
            with tarfile.open(fileobj=stream) as tree:
                tree.extractall(root, filter="data")
        yield root
