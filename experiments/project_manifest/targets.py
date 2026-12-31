"""Read stage 9 target packages using the source naming of the selected revision."""

import tomllib

from xumi_tools.project.targets import ROLES, Package, Target, closure, resolve as _resolve

__all__ = ["ROLES", "Package", "Target", "closure", "resolve"]


def source_suffix(data):
    """Archived fixtures and their relocated copies keep their original suffix."""
    source = data.get("source")
    return ".xdl" if isinstance(source, str) and source.endswith(".xdl") else ".xum"


def resolve(manifest, data=None):
    if data is None:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    return _resolve(manifest, data, source_suffix=source_suffix(data))
