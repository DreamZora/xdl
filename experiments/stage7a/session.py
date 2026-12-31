"""Exercise the candidate's persistent JSONL session against fresh CLI processes."""

import json
import os
from pathlib import Path
from select import select
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from ..stage6a.oracle import _unique_object
from ..syntax.measure_project import snapshots


def definitions(width):
    return {"Pair", *(f"{module}$W${bits}" for bits in (width, 2 * width)
                      for module in ("Counter", "Lane"))}


BASE = definitions(8)
WIDE = {"Pair", "Counter$W$32", "Lane$W$32"}
REBUILT = {"unchanged": set(), "change enable": {"Pair"}, "change W": WIDE, "change leaf": BASE}
MODES = ("sv", "v", "ir")


def check_cache(row, rebuilt, params):
    active = definitions(params.get("W", 8))
    if row.get("ok") is not True or row.get("top") != "Pair":
        raise ValueError(f"session failed: {row.get('error', 'missing Pair')}")
    for key, expected in (("rebuilt", rebuilt), ("reused", active - rebuilt)):
        actual = row.get(key)
        if not isinstance(actual, list) or sorted(actual) != sorted(expected):
            raise ValueError(f"expected {key} {sorted(expected)}, got {actual}")


def request(process, params, emit="check", **options):
    message = json.dumps({"params": params, "emit": emit, **options}) + "\n"
    process.stdin.write(message.encode())
    process.stdin.flush()
    # Large IR responses can require several reads even for a single line.
    deadline = monotonic() + 15
    line = bytearray()
    while b"\n" not in line:
        if not select([process.stdout], [], [], max(0, deadline - monotonic()))[0]:
            raise ValueError(f"timeout waiting for {emit} session response")
        chunk = os.read(process.stdout.fileno(), 65536)
        if not chunk or len(line) > 2**20:
            raise ValueError(f"missing or oversized {emit} session response")
        line.extend(chunk)
    return json.loads(line, object_pairs_hook=_unique_object)


def compare(warm, clean, mode, details):
    if details:
        error = clean.stderr.rstrip("\n")
        if (clean.returncode != 1 or clean.stdout or warm.get("ok") is not False
                or warm.get("error") != error or not all(s in error for s in details)
                or any(k in warm for k in MODES)):
            raise ValueError(f"expected {details}, cold {error!r}, warm {warm.get('error')!r}")
        return
    if clean.returncode or clean.stderr or not clean.stdout:
        raise ValueError(f"clean {mode} failed with {clean.returncode}: {clean.stderr}")
    output = clean.stdout
    if mode in ("ir", "signature"):
        output = json.loads(output, object_pairs_hook=_unique_object)
    if json.dumps(output, sort_keys=True) != json.dumps(warm.get(mode), sort_keys=True):
        raise ValueError(f"{mode} differs between warm and clean builds")


def edits(process, command, work):
    cases = list(snapshots())
    sources, defaults = cases[0][1]
    top, lane, leaf = sources
    total = 0

    def snapshot(texts, params, rebuilt, details=(), *, modes=MODES, plain=False):
        nonlocal total
        for path, text in texts.items():
            (work / path).write_text(text)
        options = [arg for k, v in params.items() for arg in ("-P", f"{k}={v}")]
        results = {}
        if plain:
            options.append("--no-source-comments")
        for mode in modes:
            response = request(process, params, mode, **({"no_source_comments": True} if plain else {}))
            clean = subprocess.run([*command, *options, "--emit", mode], cwd=work,
                                   text=True, capture_output=True, timeout=15)
            compare(response, clean, mode, details)
            if not details:
                check_cache(response, rebuilt if mode == modes[0] else set(), params)
                results[mode] = response[mode]
            total += 1
        return results

    baseline = snapshot(sources, defaults, BASE)
    counts = []
    for label, (texts, params), expected in cases:
        # Each edit must start with the original successful snapshot in cache.
        if counts:
            for path, text in sources.items():
                (work / path).write_text(text)
            if request(process, defaults).get("ok") is not True:
                raise ValueError("failed to restore initial snapshot")
        rebuilt = REBUILT[label]
        changed = snapshot(texts, params, rebuilt)
        if len(rebuilt) != expected or any(
                (changed[mode] == baseline[mode]) != (expected == 0) for mode in MODES):
            raise ValueError(f"unexpected result after {label}")
        counts.append(len(rebuilt))

    # Updating source coordinates alone must invalidate the leaf and its callers.
    moved = sources | {leaf: "\n\n" + sources[leaf]}
    snapshot(sources, defaults, BASE)
    plain = snapshot(sources, defaults, set(), modes=("sv", "v"), plain=True)
    snapshot(sources, defaults, set(), modes=("signature",))
    relocated = snapshot(moved, defaults, BASE)
    moved_plain = snapshot(moved, defaults, set(), modes=("sv", "v"), plain=True)
    for mode in ("sv", "v"):
        if "// xumi:" in moved_plain[mode] or moved_plain[mode] != plain[mode]:
            raise ValueError(f"line move changed comment-free {mode}")
        if (baseline[mode].count("xumi:" + leaf + ":1:8") != 2
                or relocated[mode].count("xumi:" + leaf + ":3:8") != 2):
            raise ValueError(f"stale Counter source map in {mode}")
    for artifact, line in ((baseline, 1), (relocated, 3)):
        for width in (8, 16):
            counter = artifact["ir"]["definitions"][f"Counter$W${width}"]
            if (counter["source"] != leaf or counter["at"]["line"] != line
                    or counter["signals"]["count"]["at"]["line"] != line + 4):
                raise ValueError(f"stale IR for {leaf}:{line} W={width}")

    # Failures must not replace the last checked snapshot. The compiler must
    # still re-read the files, even if all parameter values stayed the same.
    (work / leaf).unlink()
    snapshot({top: moved[top], lane: moved[lane]}, defaults, None, ("E_IO", leaf))
    snapshot(moved, defaults, set())
    typo = moved[leaf].replace("drive value = count", "drive value = unknown")
    snapshot(moved | {leaf: typo}, defaults, None, ("E_NAME", leaf + ":10:", "unknown"))
    snapshot(moved, defaults, set())
    snapshot(moved, {"W": 33}, None,
             ("E_CONSTRAINT", "Pair.wide", "W <= 64", "66 <= 64", lane + ":3:3", top + ":8:14"))
    snapshot(moved, {"W": 32}, definitions(32))
    return dict(rebuilt_counts=counts, checked_snapshots=len(cases), diagnostics=3,
                cold_comparisons=total)


def verify(compiler: Path):
    with TemporaryDirectory() as directory:
        work = Path(directory)
        sources, _ = next(snapshots())[1]
        top, lane, leaf = sources
        for path in sources:
            (work / path).parent.mkdir(parents=True, exist_ok=True)
        command = [compiler.resolve(), top, "--lib", lane, "--lib", leaf]
        with subprocess.Popen([*command, "--session"], cwd=work, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                summary = edits(process, command, work)
                stdout, stderr = process.communicate(timeout=15)
                if process.returncode != 1 or stdout or stderr:
                    raise ValueError(f"session after errors: exit {process.returncode}, "
                                     f"extra output {stdout[:100]!r} {stderr[:100]!r}")
                return summary
            finally:
                if process.poll() is None:
                    process.kill()
