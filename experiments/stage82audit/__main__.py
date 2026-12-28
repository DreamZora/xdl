"""Exercise the same unpacked executable across the two projects and timing flows."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from ..stage74 import digest
from ..stage74.report import require
from . import HERE


def read(path):
    return json.loads(path.read_bytes())


def stamp(data):
    import hashlib
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def collect(work, program, jit):
    summary = read(work/"accept/summary.json")
    require(summary["compiler"] == program and summary["orc"] == jit, "wrong replay programs")
    require(summary["observations"] == read(HERE.parent/"stage82/summary.json")["observations"],
            "project observations changed")
    observations = {}
    for suffix in ("t1", "t2", "t3"):
        row = read(work/suffix/"results.json")
        identity = row["identity"] if suffix == "t2" else row
        require(identity["compiler"] == program, f"wrong {suffix} compiler")
        observations[suffix] = timing_digest(suffix, row)
    return {**summary, "physical": observations}


def timing_digest(suffix, row):
    # The raw capture is independently checked by --compare. Route logs
    # include invocation-specific paths, so compare their parsed contents.
    return stamp({k: row[k] for k in dict(t1=("layouts", "seal", "tools"), t2=("phases",),
                                         t3=("bundle", "phases"))[suffix]})


def expected():
    return {k: timing_digest(k, read(HERE.parent/f"stage82{k}/results.json"))
            for k in ("t1", "t2", "t3")}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("compiler", "orc", "bundle", "libs", "out"):
        cli.add_argument("--"+key, type=Path, required=True)
    args = cli.parse_args()
    work = args.out.resolve()
    work.mkdir(parents=True)
    exe, jit = args.compiler.resolve(strict=True), args.orc.resolve(strict=True)
    hashes = digest(exe), digest(jit)

    def call(module, *args):
        subprocess.run([sys.executable, "-m", "experiments.stage82"+module, *args], check=True)
        require(hashes == (digest(exe), digest(jit)), "changed binaries")

    call("", "--compiler", exe, "--orc", jit, "--out", work/"accept")
    for key, extras in (("t1", []), ("t2", ["--libs", args.libs]), ("t3", ["--bundle", args.bundle])):
        call(key, "--compiler", exe, "--out", work/key, "--compare", *extras)
        if key == "t1":
            call("t1.global_clocks", "--routes", work/key, "--compare")
    result = collect(work, *hashes)
    require(result["physical"] == expected(), "changed physical observations")
    (work/"summary.json").write_text(json.dumps(result, indent=2, sort_keys=True)+"\n")
    print("checked six project and three timing records", *hashes)


if __name__ == "__main__":
    main()
