"""Run with python3 -m xdl_tools.editor fmt|lsp."""

import argparse
from pathlib import Path
import sys

from .server import serve
from .syntax import format_text


def main():
    parser = argparse.ArgumentParser(description="XDL editor tools")
    commands = parser.add_subparsers(dest="command", required=True)
    fmt = commands.add_parser("fmt", help="format source to stdout or check its layout")
    fmt.add_argument("file", nargs="?", default="-", help="source path, or - for stdin")
    fmt.add_argument("--check", action="store_true", help="exit 1 if the input needs formatting")
    lsp = commands.add_parser(
        "lsp", help="serve trusted workspaces on stdin/stdout",
        description="Open only trusted XDL workspaces. Imports may read relative paths including ../.")
    lsp.add_argument("--compiler", type=Path, required=True, help="trusted Rust XDL executable")
    lsp.add_argument("--project", type=Path, help="explicit xdl.toml for project checks")
    args = parser.parse_args()
    try:
        if args.command == "lsp":
            from xdl_tools.project import resolve
            project = resolve(args.project) if args.project else None
            return serve(args.compiler.resolve(strict=True), project)
        raw = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
        formatted = format_text(raw.decode("utf-8")).encode("utf-8")
        if args.check:
            return int(raw != formatted)
        sys.stdout.buffer.write(formatted)
        return 0
    except (OSError, ValueError) as exc:
        print(f"xdl-editor: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
