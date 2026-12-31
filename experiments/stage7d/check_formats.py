"""Check both RTL dialects on all frozen traces, including comment-free exports."""

import argparse
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .cases import SUITES, prepare, workloads
from .long_session import encode
from .measure import compare, digest, verify
from .rtl import bench, build_clock

DIALECTS = {"sv": "-g2012", "v": "-g2001"}
REPORTS = ("ir", "signature", "timing")


def invoke(work, cmd, **options):
    p = subprocess.run(cmd, cwd=work, capture_output=True, timeout=120, **options)
    if p.returncode or p.stderr:
        raise ValueError(f"{cmd} exited {p.returncode}: {p.stderr[:500]!r} {p.stdout[:200]!r}")
    return p.stdout


def warm_exports(work, compiler, case):
    # Switch dialect and comment policy in one live session on the same hardware.
    base = dict(version=1, top=str(case.sources[0]), libs=list(map(str, case.sources[1:])),
                params=case.params)
    requests = [(target, plain) for plain in (False, True) for target in DIALECTS]
    requests.extend((report, False) for report in REPORTS)
    data = "".join(json.dumps(dict(base, emit=[target], no_source_comments=plain)) + "\n"
                   for target, plain in requests)
    lines = invoke(work, [compiler, "--session-v1"], env={}, input=data.encode()).splitlines()
    exports = {}
    active = None
    for key, line in zip(requests, lines, strict=True):
        reply = json.loads(line)
        if reply["ok"] is not True or reply["top"] != case.top:
            raise ValueError(f"{case.name}: failed to export {key}")
        if active is None:
            active = reply["rebuilt"]
            if not active or reply["reused"]:
                raise ValueError(f"{case.name}: invalid initial build")
        elif reply["rebuilt"] or reply["reused"] != active:
            raise ValueError(f"{case.name}: failed to reuse definitions exporting {key}")
        result = reply["artifacts"][key[0]]
        exports[key] = result.encode() if key[0] in DIALECTS else encode(result)
    return exports


def without_comments(rtl):
    modules = [line for line in rtl.splitlines() if line.startswith(b"module ")]
    if not modules or any(not re.search(rb"// xumi:.*\.xum:[1-9]\d*:[1-9]\d*$", line)
                          for line in modules):
        raise ValueError("missing module source location")
    return re.sub(rb"[ \t]*// xumi:.*", b"", rtl)


def first_difference(case, expected, stdout):
    # Match the phase and port order of cases.prepare, including repeated resets.
    for index, (want, got) in enumerate(zip(expected.splitlines(), stdout.splitlines()), 1):
        if got == want:
            continue
        if len(want) != len(got):
            return None  # Keep verify's precise framing error.
        offset = 0
        for phase in ("before", "after"):
            for signal, width in case.outputs.items():
                bits = slice(offset, offset + width)
                if want[bits] != got[bits]:
                    return (f"sample {index} {phase} {signal} expected={want[bits].decode()} "
                            f"actual={got[bits].decode(errors='replace')}")
                offset += width
    return None


def replay(work, case, target, design, count, expected):
    dut = "dut." + target
    (work / dut).write_bytes(design)
    # Parse the DUT alone in its promised dialect before adding the SV bench.
    invoke(work, ["iverilog", DIALECTS[target], "-tnull", dut])
    invoke(work, ["iverilog", "-g2012", "-s", "tb", "-o", "test.vvp", dut, "tb.sv"])
    result = subprocess.run(["vvp", "-M", work.parent, "-m", "clock", "test.vvp"],
                            cwd=work, capture_output=True, timeout=120, check=True)
    try:
        verify("icarus", result.stdout, result.stderr, expected, count)
    except ValueError as error:
        fault = first_difference(case, expected, result.stdout)
        if fault:
            raise ValueError(fault) from error
        raise


def check(root, case, baseline, compiler):
    count, _, expected, _ = prepare(case, root)
    with TemporaryDirectory(dir=root) as directory:
        work = Path(directory)
        warm = warm_exports(work, compiler, case)
        for name in REPORTS:
            opts = ["--emit", name]
            current = invoke(work, case.args(compiler) + opts, env={})
            compare(current, invoke(work, case.args(baseline) + opts, env={}))
            if encode(json.loads(current)) != warm[name, False]:
                raise ValueError(f"{case.name}: different hot and cold {name}")
        (work / "pins.txt").symlink_to(root / "pins.txt")
        (work / "tb.sv").write_text(bench(case, count))
        for target in DIALECTS:
            for plain in (False, True):
                opts = ["--emit", target] + (["--no-source-comments"] if plain else [])
                try:
                    design = invoke(work, case.args(compiler) + opts, env={})
                    compare(design, invoke(work, case.args(baseline) + opts, env={}))
                    compare(design, warm[target, plain])
                    if plain:
                        compare(design, without_comments(warm[target, False]))
                    replay(work, case, target, design, count, expected)
                except (ValueError, subprocess.SubprocessError) as error:
                    raise ValueError(f"{case.name} {opts}: {error}") from error
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    binaries = [path.resolve(strict=True) for path in (args.baseline, args.compiler)]
    hashes = list(map(digest, binaries))
    total = 0
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        invoke(root, build_clock(root))
        for suite in SUITES:
            for case in workloads(suite):
                count = check(root, case, *binaries)
                total += count
                print(case.name, count, "matched", flush=True)
    if hashes != list(map(digest, binaries)):
        raise ValueError("compiler changed during checks")
    print(f"{total} samples each on SV and V, with and without source comments")
    print(f"baseline {hashes[0]}, candidate {hashes[1]}")


if __name__ == "__main__":
    main()
