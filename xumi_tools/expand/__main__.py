"""Expand a finite .xum.in template to ordinary Xumi and a topology sidecar."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

from . import expand
from .expr import decimal


def overrides(options):
    result = {}
    for option in options:
        key, sep, spelling = option.partition("=")
        if not key or not sep or key in result:
            raise ValueError(f"E_PARAM: expected a unique NAME=NUMBER, got {option!r}")
        result[key] = decimal(spelling)
    return result


def validate(source, generated, compiler, libs, libraries, library_roots=()):
    args = [compiler, source, "--emit", "ir"]
    for key, values in (("--lib", libs), ("--library", libraries), ("--library-root", library_roots)):
        for item in values:
            args.extend([key, item])
    proc = subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          text=True, timeout=120)
    if proc.returncode or proc.stderr:
        message = proc.stderr.strip()
        pattern = rf"(?:^|[ (])(?:{re.escape(str(source))}|{re.escape(str(source.resolve()))}):(\d+):"
        sites = []
        for n in dict.fromkeys(map(int, re.findall(pattern, message))):
            if 0 < n <= len(generated.spans):
                span = generated.spans[n-1]
                coords = dict(zip(span["axes"], span["coordinate"]))
                sites.append(f"{generated.template}:{span['line']} {coords} (generated line {n})")
        message = "\n".join([*sites, message])
        if proc.returncode:
            raise ValueError(f"E_COMPILER: exit {proc.returncode} {message}")
        print(message, file=sys.stderr)


def guard(output, sidecar, template, owns):
    """Allow replacing only a matching, unedited pair, never a user's input file."""
    for path in (output, sidecar):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"E_OUTPUT: expected regular file {path}")
    if output.exists() or sidecar.exists():
        if not output.exists() or not sidecar.exists():
            raise ValueError("E_OUTPUT: incomplete generated pair")
        old = json.loads(sidecar.read_bytes())
        if not (isinstance(old, dict) and old.get("version") == 1 and old.get("file") == output.name
                and old.get("sha256") == sha256(output.read_bytes()).hexdigest()
                and isinstance(old.get("templates"), dict)
                and template in old["templates"] and "parameters" in old and owns(old, template)):
            raise ValueError("E_OUTPUT: output changed or belongs to another template")


def check_destination(template, output, compiler, libs, libraries, library_roots):
    if output.suffix != ".xum":
        raise ValueError("E_OUTPUT: expected a .xum destination")
    if (libs or libraries or library_roots) and not compiler:
        raise ValueError("E_COMPILER: library inputs require --compiler")
    sidecar = output.with_name(output.name + ".json")
    if template.resolve() in (output.resolve(), sidecar.resolve()):
        raise ValueError("E_OUTPUT: destination aliases input")


def publish(output, generated, *, check, verify, owns):
    """Verify before replacing a generated pair, also supporting read-only checks."""
    sidecar = output.with_name(output.name + ".json")
    data = generated.text.encode()
    mapping = generated.sidecar(output.name).encode()
    guard(output, sidecar, generated.template, owns)
    if check:
        if not (output.exists() and output.read_bytes() == data and sidecar.read_bytes() == mapping):
            raise ValueError("E_STALE: regenerate Xumi and its source map")
        verify(output)
        return generated
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = []
    try:
        for path, content in ((output, data), (sidecar, mapping)):
            with NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as handle:
                staging.append(Path(handle.name))
                handle.write(content)
        verify(staging[0])
        guard(output, sidecar, generated.template, owns)
        staging[0].replace(output)
        staging[1].replace(sidecar)
    finally:
        for path in staging:
            path.unlink(missing_ok=True)
    return generated


def build(template, output, params, *, root=Path("."), compiler=None, libs=(), libraries=(),
          library_roots=(), check=False):
    check_destination(template, output, compiler, libs, libraries, library_roots)
    generated = expand(template, params, root=root)

    def verify(source):
        if compiler:
            validate(source, generated, compiler, libs, libraries, library_roots)

    def owns(report, name):
        return list(report["templates"]) == [name]

    return publish(output, generated, check=check, verify=verify, owns=owns)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("template", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=Path("."), help="template map root")
    parser.add_argument("-P", action="append", default=[], metavar="NAME=NUMBER")
    parser.add_argument("--compiler", type=Path, help="validate with this Rust xumi before publishing")
    parser.add_argument("--lib", type=Path, action="append", default=[])
    parser.add_argument("--library", action="append", default=[], metavar="KEY=PATH")
    parser.add_argument("--library-root", type=Path, action="append", default=[],
                        help="pass an explicit module library directory to --compiler (repeatable)")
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
