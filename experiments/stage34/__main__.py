"""Run tracked experiment tests from the repository root. Missing coverage fails."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def run_group(folder, group):
    number, modules = group
    log = folder / f"{number}.log"
    log.with_suffix(".txt").write_text("\n".join(modules) + "\n")
    with log.open("wb") as stream:
        result = subprocess.run([sys.executable, "-m", "unittest", "-v", *modules],
                                stdout=stream, stderr=subprocess.STDOUT)
    body = log.read_text(errors="replace")
    # unittest returns zero even for a missing compiler or tool that skips tests.
    count = re.findall(r"^Ran (\d+) tests? in .*$", body, re.M)
    complete = (result.returncode == 0 and len(count) == 1 and int(count[0]) > 0
                and body.rstrip().endswith("\nOK"))
    if not complete:
        print(f"Incomplete group {number}, see {log}", file=sys.stderr)
    return dict(log=log.name, modules=len(modules), exit=result.returncode,
                tests=int(count[0]) if len(count) == 1 else None, complete=complete)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--jobs", type=int, default=1)
    args = parser.parse_args()
    if Path.cwd() != Path(__file__).resolve().parents[2]:
        parser.error("run from the repository root")
    if not args.compiler.is_file() or not os.access(args.compiler, os.X_OK):
        parser.error("build the release compiler or set --compiler")
    tracked = subprocess.check_output(["git", "ls-files", "experiments/**/test*.py"], text=True)
    modules = [path[:-3].replace("/", ".") for path in tracked.splitlines()]
    if not 1 <= args.jobs <= len(modules):
        parser.error(f"expected 1..{len(modules)} jobs")
    for variable in ("XUMI", "XUMI_COMPILER", "XUMI_EDITOR_COMPILER"):
        os.environ[variable] = str(args.compiler)
    base = Path("target/stage34")
    base.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="run-", dir=base))
    print(folder, flush=True)
    compiler = sha256(args.compiler.read_bytes()).hexdigest()
    batches = [modules[i::args.jobs] for i in range(args.jobs)]
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        groups = list(pool.map(lambda group: run_group(folder, group), enumerate(batches)))
    complete = (all(group["complete"] for group in groups)
                and sha256(args.compiler.read_bytes()).hexdigest() == compiler)
    summary = dict(compiler=compiler, modules=len(modules), tests=sum(g["tests"] or 0 for g in groups),
                   complete=complete, groups=groups)
    (folder / "results.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    return int(not complete)


if __name__ == "__main__":
    raise SystemExit(main())
