"""Write new experiment observations without replacing archived evidence."""

from argparse import ArgumentTypeError
from pathlib import Path


def new_report(value):
    """Reject conflicting output paths before launching expensive checks."""
    path = Path(value)
    if path.exists() or path.is_symlink():
        raise ArgumentTypeError(f"report already exists: {path}; choose a new file")
    if not path.parent.is_dir():
        raise ArgumentTypeError(f"missing report directory: {path.parent}")
    return path


def save_report(path, text):
    """Create only after success, even if another run claimed the path meanwhile."""
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)
