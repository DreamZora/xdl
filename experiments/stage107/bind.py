"""Bind one opaque payload in a self-contained module, without importing declarations."""
import argparse
from pathlib import Path
import re

from xumi_tools.editor.syntax import IDENT, TOKEN

HEADER = re.compile(r"module ([a-z][a-z_0-9]*)\[T: type\]\(")
LAYOUT = re.compile(rf"\s*(struct|enum)\s+({IDENT})\s*\{{([^{{}}]+)\}}\s*")
FIELD = re.compile(rf"({IDENT})\s*:\s*(?:bit|uint\[[1-9][0-9]*\])")
UINT = re.compile(r"uint\[([1-9][0-9]*)\]")


def reset_value(kind, name, body, row):
    members = [item.strip() for item in body.split(",")]
    if kind == "enum":
        if all(re.fullmatch(IDENT, item) for item in members):
            return f"{name}.{members[0]}"
    else:
        fields = [FIELD.fullmatch(item) for item in members]
        if all(fields):
            init = ", ".join(f"{field[1]} = 0" for field in fields)
            return f"{name}({init})"
    raise ValueError(f"E_LAYOUT at line {row}: expected labels or flat bit/uint fields")


def bind(source, actual):
    lines = source.splitlines()
    header = HEADER.fullmatch(lines[0]) if lines else None
    if not header:
        raise ValueError("E_PARAM at line 1: expected module name[T: type](")
    widths = UINT.fullmatch(actual)
    resets = {}
    for i, line in enumerate(lines):
        if not re.match(r"\s*(struct|enum)\b", line):
            continue
        decl = LAYOUT.fullmatch(line.partition("//")[0])
        if not decl:
            raise ValueError(f"E_LAYOUT at line {i+1}: expected a single local layout")
        kind, name, body = decl.groups()
        if (name == "T" or re.fullmatch(r"u[0-9]+", name.lower())
                or name.lower() in resets):
            raise ValueError(f"E_LAYOUT at line {i+1}: ambiguous binding {name}")
        resets[name.lower()] = name, reset_value(kind, name, body, i+1)
        if name != actual:
            lines[i] = ""
    if widths:
        suffix, zero = "u" + widths[1], "0"
    else:
        suffix = actual.lower()
        if suffix not in resets or resets[suffix][0] != actual:
            raise ValueError(f"E_BIND at line 1: expected a local layout or uint[N], got {actual!r}")
        zero = resets[suffix][1]

    lines[0] = f"module {header[1]}_{suffix}("
    for i, line in enumerate(lines):
        tokens = list(TOKEN.finditer(line))
        words = [m[0] for m in tokens]
        edits = []
        for j, token in enumerate(tokens):
            if token[0] != "T":
                continue
            if words[j-2:j] == ["zero", "("] and words[j+1:j+2] == [")"]:
                edits.append((tokens[j-2].start(), tokens[j+1].end(), zero))
            elif (j and words[j-1] == ":") or words[j-2:j] == ["$packed_width", "("]:
                edits.append((token.start(), token.end(), actual))
            else:
                raise ValueError(f"E_USE at {i+1}:{token.start()+1}: expected a type position")
        for begin, end, replacement in reversed(edits):
            line = line[:begin] + replacement + line[end:]
        lines[i] = line
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("actual")
    args = parser.parse_args()
    try:
        print(bind(args.source.read_text(), args.actual), end="")
    except ValueError as error:
        parser.error(f"{args.source}: {error}")
