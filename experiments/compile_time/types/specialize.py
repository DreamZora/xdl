"""One template type parameter and one packed-word constructor, before xumi."""
import argparse
import re

from xumi_tools.editor.syntax import IDENT, TOKEN
from xumi_tools.expand import expand
from . import HERE

HEADER = re.compile(
    rf"module (?P<base>{IDENT})\[(?P<formal>{IDENT}): type = (?P<default>{IDENT}), (?P<rest>.*)")
CONSTRUCTOR = re.compile(
    rf"\s*const fn (?P<fn>{IDENT})\((?P<t>{IDENT}): type, (?P<k>{IDENT}): pos\) -> type"
    r" \{ return uint\[\$packed_width\((?P=t)\) \+ (?P=k)\] \}")
TYPE = re.compile(rf"\s*(?:struct|enum) ({IDENT}) \{{")
SOURCE = HERE / "frame.xum.in"


def specialize(source, actual=None, *, prune=True):
    """Compile an already bounded, line-oriented Xumi template to a closed module."""
    lines = source.splitlines()
    if not lines:
        raise ValueError("E_TYPE_PARAM: empty template")
    header = HEADER.fullmatch(lines[0])
    if not header:
        raise ValueError("E_TYPE_PARAM: expected one leading type parameter with a local default")
    formal = header["formal"]
    layouts = {i: m[1] for i, line in enumerate(lines) if (m := TYPE.match(line))}
    names = list(layouts.values())
    if not 1 <= len(names) <= 16 or len(set(n.lower() for n in names)) != len(names):
        raise ValueError("E_TYPE_SET: expected 1..16 distinct local layouts and output names")
    if actual is None:
        actual = header["default"]
    if header["default"] not in names or actual not in names:
        raise ValueError(f"E_TYPE_BIND at line 1: expected one of {', '.join(names)}, "
                         f"got default {header['default']!r} and argument {actual!r}")

    specs = [(i, m) for i, line in enumerate(lines) if (m := CONSTRUCTOR.fullmatch(line))]
    if len(specs) != 1:
        raise ValueError("E_TYPE_FN: expected one type function returning uint[$packed_width(T) + K]")
    index, fn = specs[0]
    if fn["t"] == fn["k"] or fn["fn"] == formal or formal in names:
        raise ValueError("E_TYPE_SHADOW: ambiguous type or constructor name")
    # No declarations are imported or injected. Keep line numbers; the
    # Rust compiler checks layout, widths and crossings on the chosen source.
    lines[index] = f"    // {fn['fn']}({actual}, extra) -> uint[$packed_width({actual}) + extra]"
    lines[0] = f"module {header['base']}_{actual.lower()}[{header['rest']}"
    for i, line in enumerate(lines):
        if i in layouts:
            # Only independent, one-line layout alternatives are allowed.
            # Otherwise dropping a declaration could hide a nested dependency.
            if not line.rstrip().endswith("}") or any(
                    word in names or word == formal for word in TOKEN.findall(line)[2:]):
                raise ValueError(f"E_TYPE_SET at line {i+1}: expected independent layouts")
            if prune and layouts[i] != actual:
                lines[i] = ""
            continue
        spans = list(TOKEN.finditer(line))
        tokens = [s[0] for s in spans]
        edits = []
        j = 0
        while j < len(tokens):
            name = tokens[j]
            if name in names and name != actual:
                raise ValueError(f"E_TYPE_USE at line {i+1}: unselected layout {name}")
            if name != formal and name != fn["fn"]:
                j += 1
                continue
            if not j or tokens[j-1] != ":":
                raise ValueError(f"E_TYPE_USE at line {i+1}: expected a type position")
            if name == formal:
                edits.append((spans[j].start(), spans[j].end(), actual))
                j += 1
            else:
                args = tokens[j+1:j+6]
                if (len(args) != 5 or args[:3] != ["(", formal, ","] or args[4] != ")"
                        or not re.fullmatch(IDENT, args[3])):
                    raise ValueError(f"E_TYPE_ARGS at line {i+1}: expected ({formal}, positive parameter)")
                edits.append((spans[j].start(), spans[j+5].end(),
                              f"uint[$packed_width({actual}) + {args[3]}]"))
                j += 6
        for start, end, replaced in reversed(edits):
            line = line[:start] + replaced + line[end:]
        lines[i] = line
    return "\n".join(lines) + "\n"


def render(actual=None):
    return specialize(expand(SOURCE, root=HERE).text, actual)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("layout", nargs="?")
    args = cli.parse_args()
    try:
        print(render(args.layout), end="")
    except ValueError as error:
        cli.error(f"{SOURCE.name}: {error}")
