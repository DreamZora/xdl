"""Bounded, data-only dispatch of an entire editable project, including subdirectories."""
import base64
import json
import os
from pathlib import Path, PurePosixPath
import re
import zlib

from ...stage183ai.transport import unique

MAX_BYTES = 1_048_576


def check_files(files):
    if not isinstance(files, dict) or not files:
        raise ValueError("expected a nonempty map of project files")
    for name, text in files.items():
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or ".." in path.parts or str(path) != name
                or "\\" in name or any(ord(c) < 32 for c in name)
                or any(str(p) in files for p in path.parents)):
            raise ValueError(f"unexpected project path: {name!r}")
        if not isinstance(text, str) or "\0" in text:
            raise ValueError("expected UTF-8 source")


def write_files(folder, files):
    check_files(files)
    folder.mkdir(parents=True)
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(text.encode())


def read_files(folder, expected):
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("unexpected draft root")
    dirs = {p for name in expected for p in (folder / name).parents if folder in p.parents}
    remaining = MAX_BYTES
    files = {}
    for path in folder.rglob("*"):
        if path.is_symlink():
            raise ValueError("a draft cannot contain links")
        if path in dirs and path.is_dir():
            continue
        name = path.relative_to(folder).as_posix()
        if name not in expected or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("unexpected file in draft")
        with path.open("rb") as f:
            data = f.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError("draft exceeds the dispatch envelope")
        files[name] = data.decode()
    if files.keys() != expected.keys():
        raise ValueError("incomplete submission")
    check_files(files)
    return {key: files[key] for key in expected}


def decode(encoded, revision):
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= 60_000:
        raise ValueError("invalid transport size")
    decoder = zlib.decompressobj()
    raw = decoder.decompress(base64.b64decode(encoded, validate=True), MAX_BYTES + 1)
    if not decoder.eof or decoder.unused_data or len(raw) > MAX_BYTES:
        raise ValueError("invalid dispatch envelope")
    data = json.loads(raw.decode(), object_pairs_hook=unique)
    if set(data) != {"revision", "prepare", "submissions"} or data["revision"] != revision:
        raise ValueError("submission for a different revision")
    if type(data["prepare"]) is not int or data["prepare"] <= 0:
        raise ValueError("expected positive preflight run ID")
    if not isinstance(data["submissions"], list) or not 1 <= len(data["submissions"]) <= 16:
        raise ValueError("invalid batch size")
    seen = set()
    for item in data["submissions"]:
        if set(item) != {"id", "number", "files"}:
            raise ValueError("invalid draft envelope")
        key = item["id"]
        if not re.fullmatch(r"0(?:0[1-9]|[1-6][0-9]|7[012])", key) or key in seen:
            raise ValueError("invalid or repeated packet ID")
        seen.add(key)
        if type(item["number"]) is not int or not 1 <= item["number"] <= 3:
            raise ValueError("invalid draft number")
        check_files(item["files"])
    return data


def load():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    inputs = event["inputs"]
    if inputs["validation"] != "ai196" or inputs["ai_action"] != "grade":
        raise ValueError("not a stage 196 grading dispatch")
    return decode(inputs["ai_payload"], os.environ["GITHUB_SHA"])


if __name__ == "__main__":
    print(load()["prepare"])
