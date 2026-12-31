"""Run with python3 -m xumi_tools.editor fmt|lsp."""

import argparse
from pathlib import Path
import sys

from .server import serve
from .session import MODES
from .syntax import format_text


def main():
    parser = argparse.ArgumentParser(description="Xumi editor tools")
    commands = parser.add_subparsers(dest="command", required=True)
    fmt = commands.add_parser("fmt", help="format source to stdout, check it or write it back")
    fmt.add_argument("file", nargs="?", default="-", help="source path, or - for stdin")
    mode = fmt.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="exit 1 if the input needs formatting")
    mode.add_argument("--write", action="store_true", help="validate and replace one named source")
    fmt.add_argument("--compiler", type=Path, help="trusted Xumi for --write (default: checkout release)")
    lsp = commands.add_parser(
        "lsp", help="serve trusted workspaces on stdin/stdout",
        description="Open only trusted Xumi workspaces. Imports may read relative paths including ../.")
    lsp.add_argument("--compiler", type=Path, required=True, help="trusted Rust Xumi executable")
    lsp.add_argument("--compiler-session", choices=MODES, default="process",
                     help="V1 child lifetime: per check (default), LSP message, or server (reuse needs POSIX)")
    for entry in (fmt, lsp):
        entry.add_argument("--project", type=Path, help="explicit xumi.toml for LSP or --write checks")
        entry.add_argument("--library", metavar="KEY=PATH", action="append", default=[],
                           help="bind a logical import for LSP or --write (repeatable)")
    args = parser.parse_args()
    try:
        if args.command == "lsp" or args.write:
            from xumi_tools.project import ProjectError, resolve
            from xumi_tools.project.manifest import library_options
            project = resolve(args.project) if args.project else None
            libraries = {}
            for key, value in library_options(args.library).items():
                if project and key in project.libraries:
                    raise ProjectError("E_LIBRARY", f"duplicate --library {key} in project")
                libraries[key] = Path(value).resolve()
            compiler = args.compiler or Path(__file__).resolve().parents[2]/"target/release/xumi"
            compiler = compiler.resolve(strict=True)
            if args.command == "lsp":
                return serve(compiler, project, libraries, args.compiler_session)
            from .write import write_source
            write_source(args.file, compiler, project, libraries)
            return 0
        if args.compiler or args.project or args.library:
            parser.error("compiler, project and library options require --write")
        raw = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
        formatted = format_text(raw.decode("utf-8")).encode("utf-8")
        if args.check:
            return int(raw != formatted)
        sys.stdout.buffer.write(formatted)
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        code = f"{exc.code}: " if hasattr(exc, "code") else ""
        print(f"xumi-editor: {code}{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
