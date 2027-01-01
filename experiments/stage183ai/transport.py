"""Unpack a single bounded dispatch without interpreting any submitted text."""
import base64
import json
import os
from pathlib import Path
import re
import zlib


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate member in dispatch")
        result[key] = value
    return result


def load():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    return decode(event["inputs"]["ai_payload"], os.environ["GITHUB_SHA"])


def decode(encoded, revision):
    if not 1 <= len(encoded) <= 60_000:
        raise ValueError("invalid transport size")
    zipped = base64.b64decode(encoded, validate=True)
    decoder = zlib.decompressobj()
    raw = decoder.decompress(zipped, 1_048_577)
    if not decoder.eof or decoder.unused_data or len(raw) > 1_048_576:
        raise ValueError("invalid dispatch envelope")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if set(data) != {"revision", "prepare", "submissions"} or data["revision"] != revision:
        raise ValueError("submission for a different revision")
    if type(data["prepare"]) is not int or data["prepare"] <= 0:
        raise ValueError("expected positive preflight run ID")
    if not isinstance(data["submissions"], list) or not 1 <= len(data["submissions"]) <= 16:
        raise ValueError("expected between 1 and 16 drafts")
    seen = set()
    for item in data["submissions"]:
        if set(item) != {"id", "number", "files"}:
            raise ValueError("invalid draft envelope")
        key = item["id"]
        number = item["number"]
        if not re.fullmatch(r"0(?:0[1-9]|[1-6][0-9]|7[012])", key) or key in seen:
            raise ValueError("invalid or repeated packet ID")
        seen.add(key)
        if type(number) is not int or not 1 <= number <= 3:
            raise ValueError("invalid draft number")
        files = item["files"]
        if not isinstance(files, dict) or any(not isinstance(text, str) for text in files.values()):
            raise ValueError("expected text sources")
        if sum(len(text.encode()) for text in files.values()) > 32768:
            raise ValueError("draft exceeds 32 KiB")
    return data


if __name__ == "__main__":
    print(load()["prepare"])
