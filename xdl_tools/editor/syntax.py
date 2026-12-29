"""Layout and declaration outlines. The Rust compiler owns syntax and name checks."""

import re
from typing import NamedTuple

from .text import line_range

# Keep in sync with src/syntax/lexer.rs, notably 1.2ns and +% / -% / +&.
IDENT = r"[A-Za-z_][A-Za-z_0-9]*"
# A compile-time builtin is one word for layout, never a user identifier.
WORD = rf"(?:{IDENT}|\$[A-Za-z_0-9]*)"
TOKEN = re.compile(rf'//.*|"[^"]*"?|{WORD}|[0-9][A-Za-z0-9_.]*|[+-]%|\+&|[=!<>]=|->|\S')
PAIRS = {"(": ")", "[": "]", "{": "}"}
# Operator and statement tokens that can introduce an expression. Avoid
# mistaking contextual words (e.g. timing) for same-named user constants.
OPERANDS = {"=", "(", "[", ",", "?", ":", "!", "+", "-", "*", "/", "&", "|",
            "^", "==", "!=", "<", ">", "<=", ">=", "+%", "-%", "+&"}


def _tokens(lines):
    for row, line in enumerate(lines):
        for match in TOKEN.finditer(line):
            if match[0].startswith("//"):
                break
            yield match[0], row, match.start()


class Reference(NamedTuple):
    target: str
    logical: bool
    position: tuple[int, int, int]  # row, start, end in Unicode scalars
    local: tuple[str, int, int] | None  # local binding token, not the full logical key


class Header(NamedTuple):
    kind: str
    name: str
    references: list[Reference]


def header(text: str) -> Header:
    """Collect dependency hints, leaving declaration checks to the compiler."""
    tokens = _tokens(text.split("\n"))
    end = ("", 0, 0)
    first = next(tokens, end)[0]
    refs = []

    def file(token, local=None):
        word, row, start = token
        if re.fullmatch(r'"(?!/)[^":\\\x00-\x1f]+\.xdl"', word):
            refs.append(Reference(word[1:-1], False, (row, start, start + len(word)), local))

    if first == "library":
        name = next(tokens, end)[0]
        for word, *_ in tokens:
            if word == "from":
                file(next(tokens, end))
        return Header(first, name if re.fullmatch(IDENT, name) else "", refs)

    keyword = first
    while keyword == "import":
        local = next(tokens, end)
        key, row, start = local
        if not re.fullmatch(IDENT, key):
            break
        keyword = next(tokens, end)[0]
        if keyword == "from":
            file(next(tokens, end), local)
            keyword = next(tokens, end)[0]
            continue
        segments = [key]
        stop = start + len(key)
        while keyword == ".":
            local = next(tokens, end)
            part, line, column = local
            if not re.fullmatch(IDENT, part):
                return Header(first, "", refs)
            segments.append(part)
            if line == row:
                stop = column + len(part)
            keyword = next(tokens, end)[0]
        if keyword == "as":
            local = next(tokens, end)
            keyword = next(tokens, end)[0]
        refs.append(Reference(".".join(segments), True, (row, start, stop), local))
    return Header(first, "", refs)


def _space(left: str, right: str, ternary: bool) -> bool:
    if left in {"(", "[", ".", "@", "!"} or right in {")", "]", ",", "."}:
        return False
    if right == ":":
        return ternary
    if right in {"(", "["}:
        return left != "]" and not re.fullmatch(WORD, left)
    return True


def format_text(text: str, indent: str = "    ", *, max_chars: int | None = None) -> str:
    """Preserve line boundaries, comment text and the exact token stream."""
    if re.search(r"\r(?!\n)", text):
        raise ValueError("use LF or CRLF line endings")
    if re.search(r"[\x00-\x08\x0e-\x1f]", text):
        raise ValueError("unexpected control character")
    stack = []
    pending = 0
    result = []
    size = 0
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
            # Keep unary signs adjacent to signed literals and timing quantities.
            # A binary subtraction (e.g. W - 1) still needs spaces on both sides.
            signed = (i >= 2 and words[i-2] in {"min", "max"} and words[i-1] in {"+", "-"}
                      and re.fullmatch(r"[0-9][0-9_.]*[A-Za-z]+", word))
            if i and words[i-1] == "-" and re.fullmatch(r"[0-9][0-9_]*", word):
                after_return = (i >= 2 and words[i-2] == "return"
                                and (i == 2 or words[i-3] not in OPERANDS))
                signed = i == 1 or words[i-2] in OPERANDS or after_return
            if i and not signed and _space(words[i - 1], word, bool(pending)):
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
        formatted = (indent * depth if line else "") + line + ("\r" if raw.endswith("\r") else "")
        size += len(formatted) + (number > 1)
        if max_chars is not None and size > max_chars:
            raise ValueError("formatted document exceeds the editor limit")
        result.append(formatted)
    if stack:
        raise ValueError(f"expected {stack[-1]} at end of file")
    return "\n".join(result)


# LSP SymbolKind for declarations. References and instance binding keys aren't declarations.
KINDS = {"library": 4, "import": 3, "export": 2, "private": 2,
         "module": 2, "inst": 19, "in": 8, "out": 8, "const": 14, "param": 14,
         "domain": 3, "channel": 19, "reg": 13, "let": 13, "port": 13,
         "sync_level": 13, "ram": 18, "rom": 18}


# Contextual spellings also occur in ordinary identifier positions. Check
# the declaration shape before entering a type or function scope.
DECLARATIONS = {"fn": (12, "("), "struct": (23, "{"), "enum": (10, "{"), "interface": (11, "{")}


def indices(tokens, cursor):
    """Skip complete index expressions without trying to evaluate their values."""
    rank = 0
    while cursor < len(tokens) and tokens[cursor].name == "[":
        rank += 1
        cursor += 1
        depth = 1
        while depth and cursor < len(tokens):
            name = tokens[cursor].name
            cursor += 1
            depth += (name == "[") - (name == "]")
    return rank, cursor


def instance_type(tokens, i):
    """Read the source spelling after inst name[index]... =, never infer an index value."""
    rank, cursor = indices(tokens, i + 1)
    if cursor + 1 >= len(tokens) or tokens[cursor].name != "=":
        raise ValueError("unknown instance syntax")
    cursor += 1
    qualifier = None
    if cursor + 1 < len(tokens) and tokens[cursor+1].name == ".":
        if cursor + 2 >= len(tokens):
            raise ValueError("incomplete qualified module name")
        qualifier = tokens[cursor]
        cursor += 2
    return rank, qualifier, tokens[cursor]


def declarations(text, tokens):
    """Yield lexical declaration sites, including both arms of static branches."""
    names = [word for word, *_ in tokens] + ["", ""]
    imports = set()
    if names[0] == "import":
        imports = {ref.local for ref in header(text).references if ref.local}
    last_binding = max((token[1:] for token in imports), default=(-1, -1))
    module = block = declaration = ""
    depth = 0
    for i, (name, row, start) in enumerate(tokens):
        if name == "{":
            if depth == 1 and names[i - 2] == "sync":
                block = "." + names[i - 1]
            depth += 1
        elif name == "}":
            depth -= 1
            if depth <= 1:
                block = declaration = ""
        if not i or not re.fullmatch(IDENT, name):
            continue
        # A reserved word can occur in a key (e.g. module as M). Within
        # the import list only the local binding token is a declaration.
        if (row, start) <= last_binding and tokens[i] not in imports:
            continue
        kind = names[i - 1]
        # In 'const fn name(' only name declares a symbol. 'const fn ='
        # still declares an ordinary constant with the contextual name fn.
        if (kind == "const" and name == "fn" and re.fullmatch(IDENT, names[i + 1])
                and names[i + 2] == "("):
            continue
        if depth == 0 and names[i + 1:i + 3] == [":", "pos"]:
            kind = "param"
        elif kind == "param":
            continue
        # 'rom' is also a legal identifier, e.g. 'let a = rom drive q = a'.
        if kind == "rom" and names[i + 1] != ":":
            continue
        following = names[i + 1]
        enters = ""
        if tokens[i] in imports:
            kind = "import"
            symbol_kind = KINDS[kind]
        elif depth == 0 and kind in ("[", ",") and names[i + 1:i + 3] == [":", "type"]:
            kind, symbol_kind = "type_param", 26
        elif depth == 1 and kind == "array" and following == "[":
            symbol_kind = 18
        elif depth == 1 and kind in DECLARATIONS and following == DECLARATIONS[kind][1]:
            symbol_kind, _ = DECLARATIONS[kind]
            enters = kind
        elif depth == 1 and declaration == "fn" and kind in {"(", ","} and following == ":":
            symbol_kind = 13  # function parameter
        elif depth == 2 and declaration == "struct" and kind in {"{", ","} and following == ":":
            symbol_kind = 8  # field
        elif depth == 2 and declaration == "enum" and kind in {"{", ","} and following in {",", "}"}:
            symbol_kind = 22  # enum member
        elif depth == 0 and kind in {"sink", "source"} and following == ":":
            symbol_kind = 8
        elif depth >= 1 and kind == "for" and following == "in":
            symbol_kind = 14  # elaboration index
        elif (kind == "in" and i >= 3 and names[i - 3] == "for"
              and re.fullmatch(IDENT, names[i - 2])):
            continue  # Loop bound, not an input declaration.
        elif kind == "import" or kind not in KINDS:
            continue
        else:
            symbol_kind = KINDS[kind]
        # Library words are still legal signal names inside a module.
        if kind == "library" and i != 1:
            continue
        if kind in {"export", "private"} and (names[0] != "library" or depth != 1):
            continue
        owner = None if kind in {"module", "library", "import"} else module + block
        yield i, kind, symbol_kind, owner
        if kind in {"module", "library"}:
            module = name
        if enters:
            declaration, block = enters, "." + name


def symbols(uri: str, text: str) -> list[dict]:
    lines = text.split("\n")
    tokens = list(_tokens(lines))
    result = []
    for i, _, symbol_kind, owner in declarations(text, tokens):
        name, row, start = tokens[i]
        span = line_range(row, lines[row], start, start + len(name))
        symbol = {"name": name, "kind": symbol_kind, "location": {"uri": uri, "range": span}}
        if owner is not None:
            symbol["containerName"] = owner
        result.append(symbol)
    return result
