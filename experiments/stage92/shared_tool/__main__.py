"""Reproduce the stage 92 declaration-fragment experiment."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile

from xumi_tools.expand.__main__ import check_destination, overrides, publish
from . import expand
from .declarations import WORD
from .mapping import check_map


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
    with NamedTemporaryFile(suffix=".xum") as probe:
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


def build(template, output, params, *, root=Path("."), compiler=None, libs=(), libraries=(),
          library_roots=(), check=False):
    library_roots = tuple(library_roots)
    check_destination(template, output, compiler, libs, libraries, library_roots)
    generated = expand(template, params, root=root, library_roots=library_roots)

    def verify(source):
        if compiler:
            validate(source, generated, compiler, libs, libraries, library_roots)
        check_inputs(generated, root)

    def owns(report, name):
        check_map(report)
        if "root_template" in report:
            return report["root_template"] == name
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
                        help="explicit directory for #use and ordinary Xumi imports (repeatable)")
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
