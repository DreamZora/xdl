"""Compare first-hit policies with the actual explicit-root and file-based CLI."""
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
    return Path(*key.split(".")).with_suffix(".xum")


def inventory():
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "stdlib", "examples", "experiments", "extensions"], cwd=ROOT
    )
    files = {ROOT / name.decode() for name in names.split(b"\0") if name}
    imports, entries, targets, indices = [], [], [], set()
    manifests = 0
    exports = []
    for path in files:
        if path.suffix == ".xum":
            body = path.read_text()
            if re.search(r"^\s*library\s+\w+\s*\{", body, re.M):
                indices.add(path)
            for line in body.splitlines():
                tokens = line.split()
                if tokens[:1] == ["import"] and tokens[2:3] != ["from"]:
                    imports.append((path, tokens[1]))
        if path.suffix == ".toml":
            data = tomllib.loads(path.read_text())
            if path.name == "package.toml":
                # These are local file IDs. Project manifests use paths instead.
                for file_id in data.get("libraries", {}).values():
                    exports.append((path.parent / data["files"][file_id]).resolve())
                continue
            if "libraries" in data:
                manifests += 1
            for key, entry in data.get("libraries", {}).items():
                entries.append((key, (path.parent / entry).resolve()))
            if isinstance(data.get("target"), dict):
                targets.append(data["target"])

    if any(path not in indices for _, path in entries):
        raise ValueError("expected every declared library to resolve to an index")
    if not set(exports) <= indices:
        raise ValueError("expected each exported library to resolve to an index")
    counts = Counter(path.parent for path in indices)
    return dict(
        logical_imports=len(imports),
        adjacent_full=sum(path.parent / relative(key) in indices for path, key in imports),
        adjacent_leaf=sum(path.parent / relative(key).name in indices for path, key in imports),
        index_files=len(indices),
        multi_index_directories=sum(n > 1 for n in counts.values()),
        std_indices=sum(path.parent == ROOT / "stdlib/std" for path in indices),
        manifests=manifests,
        extension_exports=len(exports),
        mappings=len(entries),
        distinct_mappings=len(set(entries)),
        root_suffix=sum(path.relative_to(ROOT).as_posix().endswith("/" + relative(key).as_posix())
                        for key, path in entries),
        prefix_suffix=sum(path.name == relative(key).name for key, path in entries),
        fixed_library_entry=sum(path.name == "library.xum" for _, path in entries),
        target_selections=len(targets),
        primitive_entries=sorted({Path(t["primitive"]).name for t in targets}),
    )


def replay(exe, work):
    # Put two alternative implementations under the same logical key. The
    # first-hit policy is simulated by passing the selected file explicitly.
    roots = [work / name for name in ("normal", "alternate")]
    for root in roots:
        shutil.copytree(FIXTURE / root.name, root / "basic")
    shutil.copytree(FIXTURE / "lib", roots[0] / "common")
    src = work / "src"
    src.mkdir()
    shutil.copy(FIXTURE / "low/Lower.xum", src)
    path = relative("basic.ops")
    vectors = [(a, b) for a in range(16) for b in range(16)]
    (work / "in.jsonl").write_text("".join(
        json.dumps({"inputs": {"a": a, "b": b}}) + "\n" for a, b in vectors
    ))
    cmd = [exe, "src/Lower.xum", "--library", f"common.math={roots[0] / relative('common.math')}"]

    def run(index, delta, *extra):
        binding = ["--library", f"basic.ops={index}"] if index else []
        raw = subprocess.check_output(
            [*cmd, *binding, *extra, "--sim", "in.jsonl"], cwd=work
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
    # Leaf.xum imports basic.ops. Add a matching path next to that source.
    adjacent = roots[0] / "common/basic"
    shutil.copytree(FIXTURE / "alternate", adjacent)
    shadow = run(candidates([adjacent.parent, *roots])[0], 1)
    if run(choices[0], 0) != first:
        raise ValueError("an adjacent file changed an explicit binding")
    if run(None, 0, "--library-root", roots[0]) != first:
        raise ValueError("implicit shadowing of an explicit root")
    for a, b in (roots, reversed(roots)):
        search = ["--library-root", a, "--library-root", b]
        if run(choices[0], 0, *search) != first:
            raise ValueError("root lookup overrode explicit binding")
        for mode in (["--sim", "in.jsonl"], ["--emit", "sv"]):
            proc = subprocess.run(cmd + search + mode, cwd=work, capture_output=True, text=True)
            if (proc.returncode == 0 or "E_LIBRARY" not in proc.stderr or
                    not all(str(p) in proc.stderr for p in choices)):
                raise ValueError("missing ambiguity diagnostic", proc.stderr)
    for mode in (["--sim", "in.jsonl"], ["--emit", "sv"]):
        proc = subprocess.run(cmd + mode, cwd=work, capture_output=True, text=True)
        if proc.returncode == 0 or "E_IMPORT" not in proc.stderr or "basic.ops" not in proc.stderr:
            raise ValueError("unexpected implicit lookup")
    return dict(samples=len(first), reverse_differences=sum(a != b for a, b in zip(first, reverse)),
                adjacent_differences=sum(a != b for a, b in zip(first, shadow)),
                missing_binding="E_IMPORT", explicit_binding_unchanged=True,
                both_root_orders="E_LIBRARY", root_ignores_adjacent=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/release/xumi")
    args = cli.parse_args()
    with TemporaryDirectory(prefix="xumi paths ") as folder:
        report = dict(inventory=inventory(), replay=replay(args.compiler.resolve(strict=True), Path(folder)))
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
