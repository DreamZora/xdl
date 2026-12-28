"""Compare directory conventions using tracked sources and the existing file-based CLI."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import tomllib

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "experiments/logical_project/workspace"


def relative(key):
    return Path(*key.split(".")).with_suffix(".xdl")


def inventory():
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "stdlib", "examples", "experiments"], cwd=ROOT
    )
    files = {ROOT / name.decode() for name in names.split(b"\0") if name}
    imports, entries, targets, indices = [], [], [], set()
    manifests = 0
    for path in files:
        if path.suffix == ".xdl":
            body = path.read_text()
            if re.search(r"^\s*library\s+\w+\s*\{", body, re.M):
                indices.add(path)
            for line in body.splitlines():
                tokens = line.split()
                if tokens[:1] == ["import"] and tokens[2:3] != ["from"]:
                    imports.append((path, tokens[1]))
        if path.suffix == ".toml":
            data = tomllib.loads(path.read_text())
            if "libraries" in data:
                manifests += 1
            for key, entry in data.get("libraries", {}).items():
                entries.append((key, (path.parent / entry).resolve()))
            if isinstance(data.get("target"), dict):
                targets.append(data["target"])

    if any(path not in indices for _, path in entries):
        raise ValueError("expected every declared library to resolve to an index")
    counts = Counter(path.parent for path in indices)
    return dict(
        logical_imports=len(imports),
        adjacent_full=sum(path.parent / relative(key) in indices for path, key in imports),
        adjacent_leaf=sum(path.parent / relative(key).name in indices for path, key in imports),
        index_files=len(indices),
        multi_index_directories=sum(n > 1 for n in counts.values()),
        std_indices=sum(path.parent == ROOT / "stdlib/std" for path in indices),
        manifests=manifests,
        mappings=len(entries),
        distinct_mappings=len(set(entries)),
        root_suffix=sum(path.relative_to(ROOT).as_posix().endswith("/" + relative(key).as_posix())
                        for key, path in entries),
        prefix_suffix=sum(path.name == relative(key).name for key, path in entries),
        fixed_library_entry=sum(path.name == "library.xdl" for _, path in entries),
        target_selections=len(targets),
        primitive_entries=sorted({Path(t["primitive"]).name for t in targets}),
    )


def replay(exe, work):
    # Put two alternative implementations under the same logical key. The
    # compiler sees only explicit bindings. Candidate lookup is tested here.
    roots = [work / name for name in ("normal", "alternate")]
    for root in roots:
        shutil.copytree(FIXTURE / root.name, root / "basic")
    shutil.copytree(FIXTURE / "lib", roots[0] / "common")
    src = work / "src"
    src.mkdir()
    shutil.copy(FIXTURE / "low/Lower.xdl", src)
    path = relative("basic.ops")
    vectors = [(a, b) for a in range(16) for b in range(16)]
    (work / "in.jsonl").write_text("".join(
        json.dumps({"inputs": {"a": a, "b": b}}) + "\n" for a, b in vectors
    ))
    cmd = [exe, "src/Lower.xdl", "--library", f"common.math={roots[0] / relative('common.math')}"]

    def run(index, delta):
        raw = subprocess.check_output(
            [*cmd, "--library", f"basic.ops={index}", "--sim", "in.jsonl"], cwd=work
        )
        rows = [json.loads(line) for line in raw.splitlines()]
        summary = rows.pop()
        outputs = [row["after"]["lo"] for row in rows]
        expected = [(a + b + delta) % 16 for a, b in vectors]
        if summary["engine"] != "interpreter" or summary["status"] != "ok" or outputs != expected:
            raise ValueError("unexpected selected implementation")
        return outputs

    # A first-match policy silently switches behavior when roots swap.
    def candidates(search):
        return [root / path for root in search if (root / path).is_file()]

    choices = candidates(roots)
    if len(set(choices)) != 2:
        raise ValueError("expected two candidates")
    first = run(choices[0], 0)
    reverse = run(candidates(reversed(roots))[0], 1)
    # Leaf.xdl imports basic.ops. Add a matching path next to that source.
    adjacent = roots[0] / "common/basic"
    shutil.copytree(FIXTURE / "alternate", adjacent)
    shadow = run(candidates([adjacent.parent, *roots])[0], 1)
    if run(choices[0], 0) != first:
        raise ValueError("an adjacent file changed an explicit binding")
    for mode in (["--sim", "in.jsonl"], ["--emit", "sv"]):
        proc = subprocess.run(cmd + mode, cwd=work, capture_output=True, text=True)
        if proc.returncode == 0 or "E_IMPORT" not in proc.stderr or "basic.ops" not in proc.stderr:
            raise ValueError("unexpected implicit lookup")
    return dict(samples=len(first), reverse_differences=sum(a != b for a, b in zip(first, reverse)),
                adjacent_differences=sum(a != b for a, b in zip(first, shadow)),
                missing_binding="E_IMPORT", explicit_binding_unchanged=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/release/xdl")
    args = cli.parse_args()
    with TemporaryDirectory(prefix="xdl paths ") as folder:
        report = dict(inventory=inventory(), replay=replay(args.compiler.resolve(strict=True), Path(folder)))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
