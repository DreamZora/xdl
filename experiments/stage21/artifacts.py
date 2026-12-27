"""Comparable compiler exports and source-independent IR."""
import json

from ..stage7a.runner import invoke, success

FORMATS = ("sv", "v", "rtlil", "gates")


def emit(work, command, fmt):
    args = ["--emit", fmt]
    if fmt in FORMATS:
        args.append("--no-source-comments")
    text = success(invoke(work, command, *args))
    return text if fmt in FORMATS else json.loads(text)


def ignore_spans(obj):
    if isinstance(obj, dict):
        return {k: ignore_spans(v) for k, v in obj.items() if k != "at"}
    if isinstance(obj, list):
        return [ignore_spans(v) for v in obj]
    return obj
