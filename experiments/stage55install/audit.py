"""Count file operations on one additional V1 request without timing strace."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from shutil import which
import subprocess
from tempfile import TemporaryDirectory

from ..stage54perf.fixture import LIBS, PACKAGES, line, require, sources
from ..stage54perf.probe import ENV


def inspect(compiler, work, native):
    kwargs = (dict(extensions=PACKAGES[:1]) if native else
              dict(libraries={k: str(work/v) for k, v in LIBS.items()}))
    request = line(dict(version=1, top="Product.xum", emit=["sv"], **kwargs))
    counts = []
    first = None
    for n in (1, 2):
        trace = work.parent / "trace.log"
        result = subprocess.run([which("strace"), "-qq", "-e", "trace=%file", "-s", "4096",
                                 "-o", trace, compiler, "--session-v1"], cwd=work,
                                env=ENV, capture_output=True, timeout=30, input=n*request, check=True)
        rows = list(map(json.loads, result.stdout.splitlines()))
        require(not result.stderr and len(rows) == n and all(row["ok"] for row in rows), rows)
        if n == 2:
            require(rows[0] == first and len(rows[1]["reused"]) == 3 and not rows[1]["rebuilt"]
                    and rows[1]["artifacts"] == first["artifacts"], "unexpected second response")
        first = rows[0]
        stats = Counter()
        for item in trace.read_text().splitlines():
            op = item.partition("(")[0]
            if op in ("statx", "newfstatat", "readlink", "readlinkat", "openat2"):
                stats[op] += 1
            if op == "openat" and "O_RDONLY" in item:
                if ".xum\"" in item:
                    stats["source_opens"] += 1
                if "package.toml\"" in item:
                    stats["manifest_opens"] += 1
        counts.append(stats)
    require(counts[0] <= counts[1], "inconsistent counters")
    return counts[1] - counts[0], sha256(first["artifacts"]["sv"].encode()).hexdigest()


def audit(compiler):
    require(which("strace"), "strace required")
    evidence = {}
    reference = None
    with TemporaryDirectory(dir="/tmp") as tmp:
        for key, depth in (("short", 0), ("deep", 8)):
            work = Path(tmp).resolve().joinpath(*(["subdir"] * depth), "inputs")
            work.mkdir(parents=True)
            sources(work, True)
            evidence[key] = {}
            for mode in ("exact", "native"):
                counts, sv = inspect(compiler, work, mode == "native")
                reference = reference or sv
                require(reference == sv, "different SV output")
                require(counts["manifest_opens"] == (2 if mode == "native" else 0), counts)
                evidence[key][mode] = counts
    return dict(compiler=sha256(compiler.read_bytes()).hexdigest(), counts=evidence, sv=reference)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(audit(args.compiler.resolve(strict=True)), indent=2, sort_keys=True))
