"""Xumi source locations use Unicode scalars. LSP 3.x defaults to UTF-16 units."""

from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit


def path_of(uri: str, images=()) -> Path:
    if not isinstance(uri, str) or re.search(r"[\x00-\x1f]|%(?![\da-fA-F]{2})", uri):
        raise ValueError("invalid file URI")
    parts = urlsplit(uri)
    path = Path(unquote(parts.path, errors="strict"))
    if (parts.scheme != "file" or parts.netloc not in ("", "localhost")
            or parts.query or parts.fragment or not path.is_absolute()
            or "\x00" in str(path)):
        raise ValueError("expected a local file URI")
    resolved = path.resolve()
    if path.suffix not in {".xum", ".xumt"} and resolved not in images:
        raise ValueError("expected Xumi source, timing or a declared project image")
    return resolved


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def position(line: int, character: int) -> dict:
    return {"line": line, "character": character}


def line_range(line: int, text: str, start: int, end: int) -> dict:
    return {"start": position(line, units(text[:start])),
            "end": position(line, units(text[:end]))}


def end_position(text: str) -> dict:
    return position(text.count("\n"), units(text.rpartition("\n")[2]))


def offset(text: str, point: dict) -> int:
    row, column = point["line"], point["character"]
    if type(row) is not int or type(column) is not int or row < 0 or column < 0:
        raise ValueError("expected nonnegative line and character")
    lines = text.split("\n")
    if row >= len(lines):
        raise ValueError("line outside document")
    encoded = lines[row].removesuffix("\r").encode("utf-16-le")
    if 2 * column > len(encoded):
        raise ValueError("character outside line")
    # Decoding the prefix fails if the edit would split a surrogate pair.
    return sum(len(line) + 1 for line in lines[:row]) + len(encoded[:2 * column].decode("utf-16-le"))


def apply_changes(text: str, changes: list) -> str:
    if not isinstance(changes, list) or not changes:
        raise ValueError("expected nonempty contentChanges")
    for change in changes:
        new = change["text"]
        if not isinstance(new, str):
            raise ValueError("expected text")
        new.encode("utf-8")
        if "range" not in change:
            text = new
            continue
        start, end = (offset(text, change["range"][k]) for k in ("start", "end"))
        if start > end:
            raise ValueError("reversed range")
        if "rangeLength" in change and change["rangeLength"] != units(text[start:end]):
            raise ValueError("rangeLength mismatch")
        text = text[:start] + new + text[end:]
    if re.search(r"\r(?!\n)", text):
        raise ValueError("use LF or CRLF line endings")
    return text


@dataclass(frozen=True)
class Document:
    uri: str
    version: int
    text: str

    def changed(self, version: int, changes: list) -> "Document":
        if type(version) is not int or version <= self.version:
            raise ValueError("expected newer document version")
        return Document(self.uri, version, apply_changes(self.text, changes))
