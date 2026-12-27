"""Source-to-source probes, restricted to the single-line imports and calls in the fixtures."""
import os
import re
from collections import Counter
from pathlib import Path

from . import direct, rust, zig

FILE = re.compile(r'import (\w+) from "([^"]+)"')
CALL = re.compile(r"(\binst\s+\w+\s*=\s*)((?:\w+::)+|\w+\.)\w+")
PROTOTYPES = {"rust": rust, "zig": zig, "direct": direct}


class BindingError(ValueError):
    pass


def render(path, text, style, keys):
    """Read existing file imports. Do not infer bindings from the call sites."""
    if style == "file":
        return text
    out, imports = [], {}
    for line in text.splitlines():
        match = FILE.fullmatch(line)
        if match:
            alias, source = match.groups()
            key = keys[Path(os.path.normpath(path.parent / source))]
            imports[alias] = key
            if style == "direct":
                continue
            if style == "native":
                line = "import " + key + ("" if key.split(".")[-1] == alias else " as " + alias)
            else:
                line = PROTOTYPES[style].header(key, alias)
        elif style == "direct":
            call = CALL.search(line)
            if call:
                line = replace_prefix(line, call, direct.prefix(imports[call[2][:-1]]))
        out.append(line)
    return "\n".join(out) + "\n"


def replace_prefix(line, call, new):
    return line[:call.start(2)] + new + line[call.end(2):]


def lower(path, text, style, mapping, files):
    """Resolve prototype text against project keys, then use the library's own name."""
    syntax = PROTOTYPES[style]
    body, headers, aliases = [], {}, {}

    def declare(key, n):
        if key not in mapping:
            raise BindingError(f"{path}:{n}: unknown key {key}")
        target = mapping[key]
        library = re.search(r"^library (\w+) \{", files[target], re.M)[1]
        headers[library] = f'import {library} from "{os.path.relpath(target, path.parent)}"\n'
        return library

    for n, line in enumerate(text.splitlines(), 1):
        binding = syntax.parse(line)
        if syntax is direct:
            if binding:
                line = replace_prefix(line, CALL.search(line), declare(binding, n) + ".")
        elif binding:
            key, alias = binding
            if alias in aliases:
                raise BindingError(f"{path}:{n}: duplicate name {alias}")
            aliases[alias] = declare(key, n)
            continue
        elif call := CALL.search(line):
            alias = call[2][:-1]
            if alias not in aliases:
                raise BindingError(f"{path}:{n}: missing import {alias}")
            line = replace_prefix(line, call, aliases[alias] + ".")
        body.append(line + "\n")
    return "".join(headers.values()) + "".join(body)


def cost(before, after, mapping):
    counts = Counter(mapping_bytes=sum(len(f"{k}={v}\n".encode()) for k, v in mapping.items()))
    for path, text in after.items():
        headers = [line for line in text.splitlines(keepends=True)
                   if line.startswith(("import ", "use ", "const "))]
        prefixes = [m[2] for m in CALL.finditer(text)]
        counts.update(headers=len(headers), calls=len(prefixes),
                      syntax_bytes=sum(len(s.encode()) for s in headers + prefixes),
                      touched=sum((Counter(before[path].splitlines()) -
                                   Counter(text.splitlines())).values()))
    return dict(counts)
