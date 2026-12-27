"""Prototype A. Explicit path, default final segment, optional local name."""
import re


def header(key, alias):
    return "use " + key.replace(".", "::") + (
        "" if key.split(".")[-1] == alias else f" as {alias}"
    )


def parse(line):
    match = re.fullmatch(r"use (\w+(?:::\w+)*)(?: as (\w+))?", line)
    if match:
        key = match[1].replace("::", ".")
        return key, match[2] or key.split(".")[-1]
    return None
