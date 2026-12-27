"""Layout and declaration outlines. The Rust compiler owns syntax and name checks."""

import re
from typing import NamedTuple

from .text import line_range

# Keep in sync with src/syntax/lexer.rs, notably 1.2ns and +% / -% / +&.
IDENT = r"[A-Za-z_][A-Za-z_0-9]*"
TOKEN = re.compile(rf'//.*|"[^"]*"?|{IDENT}|[0-9][A-Za-z0-9_.]*|[+-]%|\+&|[=!<>]=|\S')
PAIRS = {"(": ")", "[": "]", "{": "}"}


def _tokens(lines):
    for row, line in enumerate(lines):
        for match in TOKEN.finditer(line):
            if match[0].startswith("//"):
                break
            yield match[0], row, match.start()


class Header(NamedTuple):
    kind: str
    name: str
    paths: list[tuple[str, int, int]]  # relative spelling, row, opening quote column


def header(text: str) -> Header:
    """Collect dependency hints, leaving declaration checks to the compiler."""
    tokens = _tokens(text.split("\n"))
    first = next(tokens, ("",))[0]
    if first not in {"import", "library"}:
        return Header(first, "", [])
    name = next(tokens, ("",))[0] if first == "library" else ""
    paths = []
    previous = ""
    for word, row, start in tokens:
        if word == "module":
            break
        if previous == "from" and re.fullmatch(r'"(?!/)[^":\\\x00-\x1f]+\.xdl"', word):
            paths.append((word[1:-1], row, start))
        previous = word
    return Header(first, name if re.fullmatch(IDENT, name) else "", paths)


def _space(left: str, right: str, ternary: bool) -> bool:
    if left in {"(", "[", ".", "@", "!"} or right in {")", "]", ",", "."}:
        return False
    if right == ":":
        return ternary
    if right in {"(", "["}:
        return left != "]" and not re.fullmatch(IDENT, left)
    return True


def format_text(text: str, indent: str = "    ") -> str:
    """Preserve line boundaries, comment text and the exact token stream."""
    if re.search(r"\r(?!\n)", text):
        raise ValueError("use LF or CRLF line endings")
    if re.search(r"[\x00-\x08\x0e-\x1f]", text):
        raise ValueError("unexpected control character")
    stack = []
    pending = 0
    result = []
    for number, raw in enumerate(text.split("\n"), 1):
        words = TOKEN.findall(raw.removesuffix("\r"))
        comment = words.pop() if words and words[-1].startswith("//") else ""
        depth = len(stack)
        parts = []
        for i, word in enumerate(words):
            if word.startswith('"') and (len(word) < 2 or not word.endswith('"')):
                raise ValueError(f"line {number}: unclosed quote")
            if word in PAIRS:
                stack.append(PAIRS[word])
                if len(stack) > 256:
                    raise ValueError(f"line {number}: nesting exceeds 256")
            elif word in PAIRS.values():
                if not stack or stack.pop() != word:
                    raise ValueError(f"line {number}: unexpected {word}")
                if i == 0:
                    depth -= 1
            if i and _space(words[i - 1], word, bool(pending)):
                parts.append(" ")
            parts.append(word)
            if word == "?":
                pending += 1
            elif word == ":" and pending:
                pending -= 1
        line = "".join(parts)
        if TOKEN.findall(line) != words:
            raise ValueError(f"line {number}: layout would change tokens")
        if comment:
            line += (" " if line else "") + comment
        result.append((indent * depth if line else "") + line + ("\r" if raw.endswith("\r") else ""))
    if stack:
        raise ValueError(f"expected {stack[-1]} at end of file")
    return "\n".join(result)


# LSP SymbolKind for declarations. References and instance binding keys aren't declarations.
KINDS = {"library": 4, "import": 3, "export": 2, "private": 2,
         "module": 2, "inst": 19, "in": 8, "out": 8, "const": 14, "param": 14,
         "domain": 3, "channel": 19, "reg": 13, "let": 13, "port": 13,
         "sync_level": 13, "ram": 18, "rom": 18}


def symbols(uri: str, text: str) -> list[dict]:
    """Return flat SymbolInformation, with module and sync block as container."""
    lines = text.split("\n")
    tokens = list(_tokens(lines))
    names = [word for word, *_ in tokens] + ["", ""]
    result = []
    module = block = ""
    depth = 0
    for i, (name, row, start) in enumerate(tokens):
        if name == "{":
            if depth == 1 and names[i - 2] == "sync":
                block = "." + names[i - 1]
            depth += 1
        elif name == "}":
            depth -= 1
            if depth <= 1:
                block = ""
        if not i or not re.fullmatch(IDENT, name):
            continue
        kind = names[i - 1]
        if depth == 0 and names[i + 1:i + 3] == [":", "pos"]:
            kind = "param"
        elif kind == "param":
            continue
        # 'rom' is also a legal identifier, e.g. 'let a = rom drive q = a'.
        if kind == "rom" and names[i + 1] != ":":
            continue
        if kind not in KINDS:
            continue
        # Library words are still legal signal names inside a module.
        if kind == "library" and i != 1:
            continue
        if kind == "import" and (depth or module or names[i + 1] != "from"):
            continue
        if kind in {"export", "private"} and (names[0] != "library" or depth != 1):
            continue
        span = line_range(row, lines[row], start, start + len(name))
        symbol = {"name": name, "kind": KINDS[kind], "location": {"uri": uri, "range": span}}
        if kind in {"module", "library"}:
            module = name
        elif kind != "import":
            symbol["containerName"] = module + block
        result.append(symbol)
    return result
