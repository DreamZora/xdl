"""Replay the standalone DmaPlan combinational block against the byte model."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ...stage6a.oracle import _check, _unique_object
from ...stage7a.runner import invoke, success
from ...stage7d.measure import digest, version
from . import BASE, SIZE, plan, valid

SOURCE = Path(__file__).resolve().parents[3] / "examples/dma/DmaPlan.xum"
OUTPUTS = {"legal", "count", "beats_m1", "mask"}


def _cases():
    for n in range(1, 4097):
        padded = (n+3)//4*4
        yield "adjacent", (BASE, BASE+padded, n)
        yield "reverse_end", (BASE+SIZE-padded, BASE, n)
    for a in range(-20, 21, 4):
        for b in range(-20, 21, 4):
            left, right = BASE+4096+a, BASE+12288+b
            for n in (*range(1, 34), 4095, 4096):
                yield "pages", (left, right, n)
                yield "pages", (right, left, n)
    # Alignment, overlap, just outside either end, and alias after 32-bit wrap.
    starts = (0, BASE-4, BASE, BASE+1, BASE+2, BASE+3, BASE+4, BASE+8, BASE+12,
              BASE+4092, BASE+4096, BASE+SIZE-8, BASE+SIZE-4, BASE+SIZE, 0xfffffffc, 0xffffffff)
    for src in starts:
        for dst in starts:
            for n in (0, 1, 3, 4, 5, 7, 8, 9, 12, 13, 15, 16, 17, 4095, 4096, 4097,
                      0x7fffc000, 0x80000000, 0xfffffffc, 0xffffffff):
                yield "edges", (src, dst, n)


def cases():
    seen = set()
    for group, args in _cases():
        if args not in seen:
            seen.add(args)
            yield group, args


def expectation(src, dst, length):
    if not valid(src, dst, length):
        return dict(legal=0)
    count = plan(src, dst, length)[0][2]
    last, tail = divmod(count-1, 4)
    return dict(legal=1, count=count, beats_m1=last, mask=(1, 3, 7, 15)[tail])


def vectors(commands):
    return "".join(json.dumps(dict(inputs=dict(src=s, dst=d, length=n)), separators=(",", ":"))+"\n"
                   for _, (s, d, n) in commands)


def verify(commands, stdout):
    lines = stdout.splitlines()
    if not commands or len(lines) != len(commands)+1:
        raise ValueError(f"expected {len(commands)} samples and completion, got {len(lines)} lines")
    groups, sizes, rejected = Counter(), Counter(), 0
    checked = sha256()
    for index, (group, args) in enumerate(commands, 1):
        row = json.loads(lines[index-1], object_pairs_hook=_unique_object)
        if (set(row) != {"before", "after", "sample"} or row["before"] is not None
                or type(row["sample"]) is not int or row["sample"] != index
                or set(row["after"]) != OUTPUTS):
            raise ValueError(f"sample {index}: invalid combinational response")
        expected = expectation(*args)
        for name, value in expected.items():
            actual = row["after"][name]
            if type(actual) is not int or actual != value:
                raise ValueError(f"sample {index} {name}: expected {value}, got {actual!r}, inputs={args}")
            checked.update(bytes([actual]))
        groups[group] += 1
        if expected["legal"]:
            sizes[str(expected["count"])] += 1
        else:
            rejected += 1
    _check(lines[-1], dict(samples=len(commands), checked=0, engine="interpreter", status="ok"),
           "completion")
    return dict(samples=len(commands), groups=dict(groups), rejected=rejected, legal=sum(sizes.values()),
                count_histogram=dict(sizes), checked_outputs_sha256=checked.hexdigest())


def run(compiler):
    commands = list(cases())
    payload = vectors(commands)
    fingerprint = digest(compiler)
    with TemporaryDirectory(prefix="xumi-dma-plan-") as tmp:
        work = Path(tmp)
        (work / SOURCE.name).write_bytes(SOURCE.read_bytes())
        (work / "vectors.jsonl").write_text(payload)
        raw = success(invoke(work, [compiler, SOURCE.name], "--sim", "vectors.jsonl",
                             "--engine", "interpreter", "--batch-size", "128", timeout=60))
        report = verify(commands, raw)
        source = digest(work / SOURCE.name)
    if digest(compiler) != fingerprint or digest(SOURCE) != source:
        raise ValueError("compiler or DmaPlan source changed during replay")
    return dict(compiler=version(compiler, "--version"), compiler_sha256=fingerprint,
                source_sha256=source, vectors_sha256=sha256(payload.encode()).hexdigest(),
                engine="interpreter", **report)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    cli.add_argument("--json", type=Path)
    args = cli.parse_args()
    result = run(args.compiler.resolve(strict=True))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    print(f"DmaPlan interpreter PASS: {result['legal']} legal, {result['rejected']} rejected")


if __name__ == "__main__":
    main()
