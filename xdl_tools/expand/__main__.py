"""Expand a finite .xdl.in template to ordinary XDL and a topology sidecar."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

from ..topology.source import check_map
from . import expand
from .expr import decimal
from .declarations import WORD


def overrides(options):
    result = {}
    for option in options:
        key, sep, spelling = option.partition("=")
        if not key or not sep or key in result:
            raise ValueError(f"E_PARAM: expected a unique NAME=NUMBER, got {option!r}")
        result[key] = decimal(spelling)
    return result


def run_compiler(source, compiler, generated, spans, options=()):
    args = [compiler, source, "--emit", "signature" if generated.shared else "ir"]
    for key, values in options:
        for item in values:
            args.extend([key, item])
    proc = subprocess.run(args, stdout=subprocess.PIPE if generated.shared else subprocess.DEVNULL,
                          stderr=subprocess.PIPE, text=True, timeout=120)
    if proc.stderr or proc.returncode:
        message = proc.stderr.strip()
        pattern = rf"(?:^|[ (])(?:{re.escape(str(source))}|{re.escape(str(source.resolve()))}):(\d+):"
        sites = []
        for n in dict.fromkeys(map(int, re.findall(pattern, message))):
            if 0 < n <= len(spans) and spans[n-1]:
                span = spans[n-1]
                site = f"{span['template']}:{span['line']}"
                if "use" in span:
                    site += f" from {generated.template}:{span['use']}"
                else:
                    site += " " + str(dict(zip(span["axes"], span["coordinate"])))
                sites.append(f"{site} (generated line {n})")
        message = "\n".join([*sites, message])
        if proc.returncode:
            raise ValueError(f"E_COMPILER: exit {proc.returncode} {message}")
        print(message, file=sys.stderr)
    if generated.shared:
        return json.loads(proc.stdout)["parameters"]


def validate(source, generated, compiler, libs, libraries, library_roots):
    params = run_compiler(source, compiler, generated, generated.spans,
                          (("--lib", libs), ("--library", libraries), ("--library-root", library_roots)))
    if not generated.shared:
        return
    # Compile only the declarations again. A type or function which accidentally
    # captures the surrounding module must fail even if that caller compiles.
    names, words, lines = {}, set(), []
    for item in generated.shared.values():
        for name in item.parameters:
            if name not in params:
                raise ValueError(f"{generated.template}:{item.line}: E_SHARE: unknown parameter {name}")
            names[name] = params[name]
        for n, line in enumerate(item.lines, 1):
            tokens = set(WORD.findall(line.partition("//")[0]))
            undeclared = (tokens & params.keys()).difference(item.parameters)
            if undeclared:
                raise ValueError(f"{item.source}:{n}: E_SHARE: name parameters {sorted(undeclared)} "
                                 f"in #use at {generated.template}:{item.line}")
            words.update(tokens)
            lines.append(line)
    formals = ",".join(f"{k}:pos={v}" for k, v in names.items())
    suffix = f"[{formals}]" if names else ""
    index = 0
    while f"probe_pin_{index}" in words or f"ShareProbe{index}" in words:
        index += 1
    header = f"module ShareProbe{index}{suffix}(in probe_pin_{index}:bit) {{"
    spans = [None, *(span for span in generated.spans if "use" in span)]
    with NamedTemporaryFile(suffix=".xdl") as probe:
        probe.write("\n".join([header, *lines, "}", ""]).encode())
        probe.flush()
        run_compiler(Path(probe.name), compiler, generated, spans)


def check_inputs(generated, root):
    if not generated.shared:
        return
    dependencies = {d.source: d.digest for d in generated.shared.values()}
    dependencies[generated.template] = generated.digest
    for name, digest in dependencies.items():
        path = root.resolve() / name
        if path.resolve() != path or not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"E_STALE: source {name} changed during expansion")


def guard(output, sidecar, generated):
    """Allow replacing only a matching, unedited pair, never a user's input file."""
    for path in (output, sidecar):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"E_OUTPUT: expected regular file {path}")
    if output.exists() or sidecar.exists():
        if not output.exists() or not sidecar.exists():
            raise ValueError("E_OUTPUT: incomplete generated pair")
        old = json.loads(sidecar.read_bytes())
        if isinstance(old, dict):
            check_map(old)
        if not (isinstance(old, dict) and old.get("version") == 1 and old.get("file") == output.name
                and old.get("sha256") == sha256(output.read_bytes()).hexdigest()
                and isinstance(old.get("templates"), dict)
                and generated.template in old["templates"] and "parameters" in old
                and (old.get("root_template") == generated.template
                     if "root_template" in old else list(old["templates"]) == [generated.template])):
            raise ValueError("E_OUTPUT: output changed or belongs to another template")


def build(template, output, params, *, root=Path("."), compiler=None, libs=(), libraries=(),
          library_roots=(), check=False):
    if output.suffix != ".xdl":
        raise ValueError("E_OUTPUT: expected a .xdl destination")
    if (libs or libraries or library_roots) and not compiler:
        raise ValueError("E_COMPILER: library inputs require --compiler")
    sidecar = output.with_name(output.name + ".json")
    if template.resolve() in (output.resolve(), sidecar.resolve()):
        raise ValueError("E_OUTPUT: destination aliases input")
    library_roots = tuple(library_roots)
    generated = expand(template, params, root=root, library_roots=library_roots)
    data = generated.text.encode()
    mapping = generated.sidecar(output.name).encode()
    guard(output, sidecar, generated)
    if check:
        if not (output.exists() and output.read_bytes() == data and sidecar.read_bytes() == mapping):
            raise ValueError("E_STALE: regenerate XDL and its source map")
        if compiler:
            validate(output, generated, compiler, libs, libraries, library_roots)
        check_inputs(generated, root)
        return generated
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = []
    try:
        for path, content in ((output, data), (sidecar, mapping)):
            with NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as handle:
                staging.append(Path(handle.name))
                handle.write(content)
        if compiler:
            validate(staging[0], generated, compiler, libs, libraries, library_roots)
        check_inputs(generated, root)
        guard(output, sidecar, generated)
        staging[0].replace(output)
        staging[1].replace(sidecar)
    finally:
        for path in staging:
            path.unlink(missing_ok=True)
    return generated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("."), help="template map root")
    parser.add_argument("-P", action="append", default=[], metavar="NAME=NUMBER")
    parser.add_argument("--compiler", type=Path, help="validate with this Rust xdl before publishing")
    parser.add_argument("--lib", type=Path, action="append", default=[])
    parser.add_argument("--library", action="append", default=[], metavar="KEY=PATH")
    parser.add_argument("--library-root", type=Path, action="append", default=[],
                        help="explicit directory for #use and ordinary XDL imports (repeatable)")
    parser.add_argument("--check", action="store_true", help="compare both files without writing")
    args = parser.parse_args()
    try:
        result = build(args.template, args.output, overrides(args.P), root=args.root,
                       compiler=args.compiler, libs=args.lib, libraries=args.library,
                       library_roots=args.library_root, check=args.check)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    print(json.dumps(dict(file=str(args.output), lines=len(result.spans), checked=args.check,
                          parameters=result.parameters, compiled=args.compiler is not None)))


if __name__ == "__main__":
    main()
