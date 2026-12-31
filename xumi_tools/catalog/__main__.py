"""Inspect public Xumi components or print explicit library bindings. Never edits projects."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

from . import STANDARD, bindings, select
from ..project import ProjectError
from ..project.manifest import library_flags


def arguments():
    parser = argparse.ArgumentParser(prog="python3 -m xumi_tools catalog", description=__doc__,
                                     epilog="Example: python3 -m xumi_tools catalog show --std std.flow.stored -P W=16")
    actions = parser.add_subparsers(dest="action", required=True)
    for name, info in (("list", "list public exports from library headers"),
                       ("show", "compile one export and print its interface"),
                       ("check", "compile each selected export with its catalog type samples"),
                       ("select", "print CLI bindings or a [libraries] fragment")):
        cmd = actions.add_parser(name, help=info, description=info)
        cmd.add_argument("--compiler", type=Path, default=Path("target/release/xumi"),
                         help="trusted Xumi binary (default target/release/xumi)")
        cmd.add_argument("--std", action="store_true", help="include the bundled standard library map")
        cmd.add_argument("--catalog", type=Path, action="append", default=[], metavar="FILE",
                         help="TOML [libraries] map, relative to its own directory (repeatable)")
        cmd.add_argument("--library", action="append", default=[], metavar="KEY=FILE",
                         help="bind a Xumi library relative to the current directory (repeatable)")
        output = cmd.add_mutually_exclusive_group()
        output.add_argument("--json", action="store_true", help="machine-readable output")
        if name == "select":
            output.add_argument("--toml", type=Path, metavar="DIR",
                                help="print a [libraries] fragment relative to an existing project directory")
        if name == "show":
            cmd.add_argument("member", metavar="KEY.MODULE")
            cmd.add_argument("--type", dest="types", action="append", default=[], metavar="NAME=WORD")
            cmd.add_argument("-P", action="append", default=[], metavar="NAME=VALUE")
        else:
            cmd.add_argument("keys", nargs="+" if name == "select" else "*", metavar="KEY",
                             help="logical keys (default all supplied keys)" if name != "select" else "logical keys")
        if name in ("show", "check"):
            cmd.add_argument("--image", action="append", default=[], metavar="NAME=FILE")
    return parser.parse_args()


def fragment(paths, directory):
    base = directory.resolve(strict=True)
    if not base.is_dir():
        raise ProjectError("E_INPUT", f"expected a project directory, got {base}")
    lines = ["[libraries]"]
    for key, path in sorted(paths.items()):
        # A project manifest canonicalizes paths before imports are resolved.
        # Do not silently move a symlinked index relative to its member files.
        if path.resolve(strict=True) != path:
            raise ProjectError("E_INPUT", f"{key}: supply the resolved index path for TOML output")
        value = Path(os.path.relpath(path, base)).as_posix()
        lines.append(f'"{key}" = {json.dumps(value, ensure_ascii=False)}')
    return "\n".join(lines)


def pairs(values):
    return ", ".join(f"{k}={v}" for k, v in sorted(values.items()))


def describe(result):
    sig = result["signature"]
    lines = [result["member"], sig["source"], "SHA-256 "+result["sha256"]]
    sample = result.get("sample", {})
    if sample:
        lines.append("  sample " + pairs(sample))
    types = {k: v["type"] for k, v in sig.get("type_parameters", {}).items() if k not in sample}
    if types:
        lines.append("  type " + pairs(types))
    if sig["parameters"]:
        lines.append("  parameters  " + pairs(sig["parameters"]))
    lines.extend("  where "+row["text"] for row in sig["constraints"])
    for name, domain in sig["domains"].items():
        rst = domain["reset"]
        reset = "none"
        if rst:
            level = "high" if rst["active_high"] else "low"
            reset = f'{rst["mode"]} {level}({rst["signal"]})'
        lines.append(f'  domain {name} = {domain["edge"]}({domain["clock"]}) reset {reset}')
    if latch := sig["latch"]:
        level = "high" if latch["high"] else "low"
        lines.append(f'  latch {level}({latch["gate"]})')
    for side, label in (("inputs", "in"), ("outputs", "out")):
        for name, port in sig[side].items():
            tag = " @"+port["domain"] if port["domain"] else ""
            lines.append(f'  {label:3} {name}: {port["type"]}{tag}  (line {port["at"]["line"]})')
    return "\n".join(lines)


def query(args, *, notices=None):
    mapping = bindings(([STANDARD] if args.std else [])+args.catalog, args.library)
    if args.action == "show":
        key, _, name = args.member.rpartition(".")
        if not key or not name:
            raise ProjectError("E_LIBRARY", "expected KEY.MODULE")
        keys = [key]
    else:
        keys = args.keys
    with select(args.compiler, mapping, keys) as chosen:
        if args.action == "show":
            result = chosen.signature(args.member, args.P, args.image, types=args.types, notices=notices)
            return result if args.json else describe(result)
        if args.action == "select":
            if args.toml:
                return fragment(chosen.libraries, args.toml)
            flags = library_flags({k: os.path.relpath(v) for k, v in chosen.libraries.items()})
            return flags if args.json else shlex.join(flags)
        if args.action == "list":
            if args.json:
                return chosen.groups
            return "\n".join(f'{k} ({v["name"]})  '+", ".join(sorted(v["exports"]))
                             for k, v in chosen.groups.items())
        unknown = chosen.samples.keys() - chosen.public.keys()
        if unknown:
            raise ProjectError("E_CATALOG", f"{min(unknown)}: sample does not name a public export")
        checked = {}
        for member in sorted(chosen.public):
            result = chosen.signature(member, images=args.image, notices=notices)
            checked[member] = result["sha256"]
        count = len(chosen.graph)-1  # Do not count the temporary importer.
        if args.json:
            result = dict(status="ok", keys=keys or sorted(mapping), sources=count, checked=checked)
            if chosen.samples:
                result["samples"] = chosen.samples
            return result
        lines = [f"Checked {len(checked)} public signatures in {len(chosen.groups)} libraries ({count} files)"]
        lines.extend(f"  {k}  sample {pairs(v)}" for k, v in sorted(chosen.samples.items()))
        return "\n".join(lines)


def main():
    args = arguments()
    try:
        notices = []
        output = query(args, notices=notices)
        for line in dict.fromkeys(notices):
            print(line, file=sys.stderr)
        print(json.dumps(output, indent=2, ensure_ascii=False, sort_keys=True) if args.json else output)
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="failed", code=getattr(exc, "code", "E_CATALOG"),
                              message=str(exc)), ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
