"""Replay a declarative xumi.toml using only its declared inputs and a Rust Xumi binary."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from .targets import ROLES, closure, resolve, source_suffix


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def snapshot(manifest, directory):
    """Materialize a stable selection, preserving paths across sibling directories."""
    manifest = manifest.resolve(strict=True)
    base = manifest.parent
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    unknown = data.keys() - {"version", "top", "source", "libs", "timing", "params", "tests", "target"}
    if unknown:
        raise ValueError(f"unknown fields {sorted(unknown)}")
    if type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError("expected version = 1")
    top = data.get("top")
    if not isinstance(top, str) or not top.isidentifier():
        raise ValueError("expected top module name")
    params = data.get("params", {})
    if not isinstance(params, dict) or any(
        not k.isidentifier() or type(v) is not int or v < 0 for k, v in params.items()
    ):
        raise ValueError("params must map parameter names to natural numbers")
    tests = data.get("tests")
    if not isinstance(tests, dict) or not tests or not all(tests):
        raise ValueError("expected at least one named test")

    files = {}

    def select(name, suffix):
        if not isinstance(name, str) or Path(name).is_absolute() or Path(name).suffix != suffix:
            raise ValueError(f"expected relative {suffix} path, got {name!r}")
        path = (base / name).resolve(strict=True)
        key = os.path.relpath(path, base)
        if key.startswith("-"):
            key = "./" + key
        if key in files:
            raise ValueError(f"duplicate input {key}")
        if not path.is_file():
            raise ValueError(f"not a file: {key}")
        files[key] = path
        return key

    def paths(field, suffix):
        names = data.get(field, [])
        if not isinstance(names, list):
            raise ValueError(f"expected an array of {field}")
        return sorted(select(x, suffix) for x in names)

    suffix = source_suffix(data)
    source = select(data.get("source"), suffix)
    libs = paths("libs", suffix)
    timing = paths("timing", suffix + "t")
    vectors = {name: select(file, ".jsonl") for name, file in sorted(tests.items())}

    target = resolve(manifest, data) if "target" in data else None
    if target:
        lock = target.lock()
        for package in target.packages.values():
            libs.extend(select(os.path.relpath(path, base), suffix) for path in package.libs)
        libs.sort()
        for package in target.packages.values():
            for path in [package.path, *package.files.values()]:
                files.setdefault(os.path.relpath(path, base), path)

    root = Path(os.path.commonpath([base, *files.values()]))
    work = directory / base.relative_to(root)
    work.mkdir(parents=True, exist_ok=True)
    hashes = {}
    for name, path in sorted(files.items()):
        contents = path.read_bytes()
        dest = directory / path.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(contents)
        hashes[name] = sha256(contents).hexdigest()

    design = dict(top=top, source=source, libs=libs, params=params)
    inputs = dict(**design, timing=timing, tests=vectors, sha256=hashes)
    inputs["digests"] = dict(
        hardware=digest([design, [hashes[name] for name in [source, *libs]]]),
        timing=digest([(name, hashes[name]) for name in timing]),
        tests=digest([(name, path, hashes[path]) for name, path in vectors.items()]),
    )
    if target:
        copied = work / manifest.name
        copied.write_bytes(manifest.read_bytes())
        if tomllib.loads(copied.read_text(encoding="utf-8")) != data or resolve(copied).lock() != lock:
            raise ValueError(f"{manifest}: changed or non-relocatable package inputs")
        inputs["target"] = lock
        inputs["digests"].update({role: digest(closure(lock, role)) for role in ROLES})
    return work, inputs


def invoke(work, command, *args):
    result = subprocess.run([*command, *args], cwd=work, capture_output=True, timeout=30)
    if result.returncode:
        raise ValueError(f"{' '.join(args)} exited {result.returncode}: "
                         + result.stderr.decode(errors="replace").strip())
    return result.stdout


def check_trace(name, vectors, trace):
    rows = vectors.splitlines()
    lines = trace.splitlines()
    if not rows or len(lines) != len(rows) + 1:
        raise ValueError(f"{name}: expected {len(rows)} nonempty samples and completion")
    for index, (row, line) in enumerate(zip(rows, lines), 1):
        stimulus = json.loads(row)
        actual = json.loads(line)
        if (not stimulus.get("expect") or type(actual.get("sample")) is not int
                or actual["sample"] != index):
            raise ValueError(f"{name} sample {index}: missing expectation or wrong sample")
        for field, phase in (("expect", "after"), ("before", "before")):
            if field in stimulus and canonical(stimulus[field]) != canonical(actual.get(phase)):
                raise ValueError(f"{name} sample {index}: {phase} mismatch")
    expected = dict(engine="interpreter", status="ok", samples=len(rows), checked=len(rows))
    if canonical(json.loads(lines[-1])) != canonical(expected):
        raise ValueError(f"{name}: incomplete replay")
    return dict(samples=len(rows), sha256=sha256(trace).hexdigest())


def command_for(compiler, inputs):
    command = [compiler, inputs["source"]]
    for name in inputs["libs"]:
        command.extend(["--lib", name])
    for name in inputs["timing"]:
        command.extend(["--timing", name])
    for key, value in sorted(inputs["params"].items()):
        command.extend(["-P", f"{key}={value}"])
    return command


def replay(work, inputs, compiler):
    compiler = compiler.resolve(strict=True)
    identity = dict(version=invoke(work, [compiler], "--version").decode().strip(),
                    sha256=sha256(compiler.read_bytes()).hexdigest())
    command = command_for(compiler, inputs)
    graph = json.loads(invoke(work, command, "--emit", "ir"))
    if graph.get("format") == "xumi-project-v1":
        definitions, top = graph["definitions"], graph["top"]
    else:
        definitions, top = {graph["module"]: graph}, graph["module"]
    if top != inputs["top"]:
        raise ValueError(f"expected top {inputs['top']}, got {top}")
    hierarchy = {
        name: dict(source=item["source"], params=item["parameters"],
                   instances={k: v["definition"] for k, v in item.get("instances", {}).items()})
        for name, item in definitions.items()
    }
    timing = json.loads(invoke(work, command, "--emit", "timing"))
    traces = {}
    for name, path in inputs["tests"].items():
        trace = invoke(work, command, "--sim", path)
        traces[name] = check_trace(name, (work / path).read_bytes(), trace)
    return dict(compiler=identity, hierarchy=hierarchy, ir_sha256=digest(graph),
                timing_sha256=digest(timing), clocks=timing["clocks"], traces=traces)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--inputs", action="store_true", help="resolve inputs only, no compilation")
    group.add_argument("--compiler", type=Path, help="Rust xumi executable")
    args = parser.parse_args()
    try:
        with TemporaryDirectory() as tmp:
            work, inputs = snapshot(args.manifest, Path(tmp))
            report = dict(format="xumi-manifest-v1", inputs=inputs, status="not_run")
            if args.compiler:
                report.update(replay(work, inputs, args.compiler), status="passed")
            print(json.dumps(report, sort_keys=True, indent=2))
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(f"{args.manifest}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
