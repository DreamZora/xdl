"""Explicit, source-mapped declaration fragments for the XDL template tool."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from .expr import NAME

DIRECTIVE = re.compile(rf"#use\s+({NAME}(?:\.{NAME})*)(?:\[\s*({NAME}(?:\s*,\s*{NAME})*)\s*\])?")
# Structural guard only. The compiler checks the actual declaration grammar,
# names, types, function bodies and elaboration of each use.
HEADER = re.compile(rf"(struct|enum|interface|fn)\s+({NAME})\b")
WORD = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")


@dataclass(frozen=True)
class Shared:
    key: str
    parameters: tuple[str, ...]
    line: int
    source: str
    digest: str
    lines: tuple[str, ...]


def locate(key, roots, base):
    relative = Path(*key.split(".")).with_suffix(".xdld")
    found = []
    for directory in roots:
        source = directory / relative
        if source.is_symlink() or source.exists():
            actual = source.resolve(strict=True)
            if not actual.is_relative_to(directory) or not actual.is_relative_to(base):
                raise ValueError(f"E_SHARE: {source} escapes its declared roots")
            if actual != source or not actual.is_file():
                raise ValueError(f"E_SHARE: expected a regular file without aliases at {source}")
            found.append(source)
    if not found:
        raise ValueError(f"E_IMPORT: {key} needs an explicit --library-root containing {relative}")
    if len(found) > 1:
        raise ValueError(f"E_LIBRARY: ambiguous declaration key {key}: {found}")
    return found[0]


def declarations(source, lines):
    """A fragment cannot close the consumer's block or add executable statements."""
    code = "\n".join(line.partition("//")[0] for line in lines)
    start, count, at = 0, 0, 1
    while start < len(code):
        if code[start].isspace():
            at += code[start] == "\n"
            start += 1
            continue
        match = HEADER.match(code, start)
        op = code.find("{", start)
        end = code.find("}", op + 1)
        if (not match or op == -1 or end == -1 or "}" in code[start:op]
                or "{" in code[op + 1:end]):
            raise ValueError(f"{source}:{at}: E_SHARE: expected a struct, enum, interface or fn")
        yield match[2], at
        count += 1
        at += code.count("\n", start, end)
        start = end + 1
    if not count:
        raise ValueError(f"{source}: E_SHARE: no declarations")


def resolve(uses, directories, base, limit):
    """Read only requested names. Never search beside a template or in the cwd."""
    if not uses:
        return {}
    roots = [Path(p).resolve(strict=True) for p in directories]
    if not all(root.is_dir() for root in roots):
        raise ValueError("E_LIBRARY: --library-root expects directories")
    result, owners, seen = {}, {}, set()
    for line, raw in uses:
        match = DIRECTIVE.fullmatch(raw)
        if not match:
            raise ValueError(f"E_SHARE: line {line}: expected #use logical.key[PARAM, ...]")
        key, names = match.groups()
        params = tuple(re.split(r"\s*,\s*", names)) if names else ()
        if len(set(params)) != len(params) or key in seen:
            raise ValueError(f"E_DUP: line {line}: repeated declaration key or parameter for {key}")
        seen.add(key)
        try:
            path = locate(key, roots, base)
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValueError(f"line {line}: {exc}") from exc
        name = path.relative_to(base).as_posix()
        with path.open("rb") as handle:
            data = handle.read(limit + 1)
        limit -= len(data)
        if limit < 0:
            raise ValueError("E_QUOTA: declaration inputs exceed template budget")
        text = data.decode("utf-8").replace("\r\n", "\n")
        if re.search(r"[\x00-\x08\x0b-\x1f\x7f\x85\u2028\u2029]", text):
            raise ValueError(f"E_SHARE: {name}: unsupported control character or line break")
        lines = tuple(text.splitlines())
        if any(len(line) > 4096 for line in lines):
            raise ValueError(f"E_QUOTA: {name}: declaration line exceeds 4096 characters")
        for symbol, at in declarations(name, lines):
            site = f"{name}:{at}"
            if symbol in owners:
                raise ValueError(f"{site}: E_DUP: {symbol} already declared at {owners[symbol]}")
            owners[symbol] = site
        result[line] = Shared(key, params, line, name, sha256(data).hexdigest(), lines)
    return result
