"""Count project reads and per-request index probes separately from timed runs."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from xumi_tools.project import ProjectError, digest, resolve
from .__main__ import prepare
from .fixture import LIBS, PACKAGES, line, requests, require


def reads(manifest, compiler):
    original = Path.open
    paths = Counter()

    def record(path, *args, **kwargs):
        if path.is_relative_to(manifest.parent):
            paths[path.relative_to(manifest.parent).as_posix()] += 1
        return original(path, *args, **kwargs)

    with patch.object(Path, "open", record):
        project = resolve(manifest, compiler=compiler)
        opening = paths.copy()
        paths.clear()
        project.verify_lock()
        return dict(resolve=opening, verify=paths)


def probes(compiler, directory, leaf, mode):
    _, tasks = requests("exact" if mode == "exact" else "roots", leaf)
    request = tasks["prime"]
    if mode == "override":
        request["libraries"] = LIBS
    result = subprocess.run(["strace", "-qq", "-e", "trace=%file", "-s", "256",
                             compiler, "--session-v1"], cwd=directory, capture_output=True,
                            input=line(request)*2, timeout=15, check=True)
    cold, hot = map(json.loads, result.stdout.splitlines())
    require(cold["ok"] and not cold["plan_reused"] and hot["plan_reused"]
            and hot["trace"] == cold["trace"], mode)
    rows = [r for r in result.stderr.decode().splitlines() if '/ops.xum"' in r]
    checked = [r for r in rows if "AT_SYMLINK_NOFOLLOW" in r]
    opened = sum(r.startswith("openat(") for r in rows)
    require(opened == 4 and len(checked) == (8 if mode == "roots" else 0), rows)
    return dict(opens=opened, probes=len(checked), missing=sum(" ENOENT " in r for r in checked))


def scopes(compiler, ctx):
    # Observe the actual Rust operation, without adding this instrumentation
    # to the process-latency measurements.
    calls = {}
    for name in ("pinned", "extension"):
        with patch.object(subprocess, "run", wraps=subprocess.run) as probe:
            p = resolve(ctx[name], compiler=compiler)
            p.verify_lock()
        commands = [call.args[0] for call in probe.call_args_list]
        calls[name] = [cmd[cmd.index("--emit")+1] for cmd in commands]
    require(calls == dict(pinned=["sources"], extension=["source-graph"]), calls)
    manifest = ctx["extension"]
    root = manifest.parent
    configuration = root / PACKAGES[0] / "package.toml"
    member = root / PACKAGES[1] / "Multiply.xum"
    failures = {}
    for path, changed, expected in [
            (configuration, configuration.read_text().partition("[dependencies]")[0], "E_EXTENSION"),
            (member, member.read_text()+"// modified\n", "E_LOCK")]:
        saved = path.read_bytes()
        path.write_text(changed)
        try:
            resolve(manifest, compiler=compiler).verify_lock()
        except ProjectError as exc:
            require(exc.code == expected, str(exc))
            failures[path.name] = exc.code
        else:
            raise ValueError(f"unnoticed dependency change: {path}")
        finally:
            path.write_bytes(saved)
        resolve(manifest, compiler=compiler).verify_lock()
    return dict(calls=calls, failures=failures)


def identities(compiler, manifest):
    """An unlisted directory cannot re-export private files under another name."""
    root = manifest.parent
    parent, private = [root / name for name in PACKAGES]
    top = root / "Product.xum"
    base = manifest.read_text()
    original = top.read_text()
    entry = parent / "package.toml"
    saved = entry.read_text()
    alias = root / "alias"
    alias.mkdir()
    try:
        # Register only the calling package. The second one remains private.
        manifest.write_text(base.replace(json.dumps(PACKAGES), json.dumps(PACKAGES[:1])))
        direct = resolve(manifest, compiler=compiler)
        require(set(direct.extensions.packages) == {"bench.exec"}, "exposed dependency")
        # A symlink component removed by .. must not change the dependency.
        (parent / "decoy").symlink_to(alias, target_is_directory=True)
        entry.write_text(saved.replace("../../../second root", "decoy/../../../../second root"))
        resolved = resolve(manifest, compiler=compiler)
        require(resolved.extensions.closure["bench.base"].directory == private, "wrong dependency")
        entry.write_text(saved)
        top.write_text(original.replace("import bench.exec.ops as Exec", 'import Cells from "alias/ops.xum"')
                       .replace("Exec.Calculate", "Cells.Multiply"))
        for name in ("Multiply.xum", "ops.xum"):
            (alias / name).hardlink_to(private / name)
        try:
            resolve(manifest, compiler=compiler)
        except ProjectError as exc:
            require(exc.code == "E_EXTENSION" and "undeclared alias" in str(exc), str(exc))
        else:
            raise ValueError("unregistered hard links accepted")
    finally:
        entry.write_text(saved)
        top.write_text(original)
        manifest.write_text(base)
    # Other links existing on disk must not prevent the legal project from reopening.
    resolve(manifest, compiler=compiler).verify_lock()
    return dict(private="bench.base", normalized=True, hardlink="E_EXTENSION", restored=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    parser.add_argument("--scopes", action="store_true", help="exercise the source-graph permission checks")
    parser.add_argument("--lock-only", action="store_true", help="audit project permissions without strace")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    with TemporaryDirectory() as tmp:
        ctx = prepare(Path(tmp).resolve(), compiler)
        result = dict(compiler=digest(compiler),
                      python={k: reads(ctx[k], compiler) for k in ("pinned", "extension")})
        if args.lock_only:
            result["identity"] = identities(compiler, ctx["extension"])
        else:
            result["session"] = {k: probes(compiler, *ctx["roots"], k) for k in ("exact", "roots", "override")}
        if args.scopes or args.lock_only:
            result["scopes"] = scopes(compiler, ctx)
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
