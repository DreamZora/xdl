"""Reformat three real designs in private copies, then compare cold compiler results."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from xumi_tools.editor.syntax import TOKEN, format_text
from xumi_tools.project import build, digest, encoded, ProjectError, resolve
from ..logical_project.__main__ import VECTORS
from ..stage39hold import oracle


HERE = Path(__file__).resolve().parent
CASES = {
    "logical_project/workspace": ("PipeAdd.xum", "low/Lower.xum", "lib/math.xum",
                                  "lib/Leaf.xum", "normal/Add.xum", "io.xumt"),
    "stage15": ("Ram.xum", "ram.xumt"),
    "stage39hold/project": ("Join.xum", "Crc8Byte.xum"),
}
TARGETS = ["ir", "timing", "sv", "v", "rtlil", "gates"]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def normalize(obj):
    if isinstance(obj, list):
        return [normalize(v) for v in obj]
    if isinstance(obj, dict):
        if set(obj) in ({"line", "column", "end_column"},
                        {"file", "kind", "line", "column", "end_column"}):
            return {k: v for k, v in obj.items() if k not in ("column", "end_column")}
        return {k: normalize(v) for k, v in obj.items()}
    return obj


def snapshot(compiler, work, events):
    project = resolve(work/"xumi.toml")
    mode = "events" if events else "sim"
    req = dict(version=1, top=project.relative(project.source), params=project.params, emit=TARGETS,
               libs=[project.relative(p) for p in project.libs], timing=[project.relative(p) for p in project.timing],
               libraries=project.library_paths(), images=project.image_paths(), no_source_comments=True)
    req[mode] = "inputs.jsonl"
    raw = subprocess.run([compiler, "--session-v1"], cwd=work, capture_output=True,
                         input=json.dumps(req).encode()+b"\n", timeout=40)
    reply = json.loads(raw.stdout)
    require(raw.returncode == 0 and reply["ok"] and reply["top"] == project.top,
            reply.get("diagnostic", raw.stderr))
    data = reply["artifacts"]
    require(set(data) == set(TARGETS), "incomplete outputs")
    trace = reply["trace"]
    vectors = (work/"inputs.jsonl").read_bytes().splitlines()
    unit = "event" if events else "sample"
    end = dict(engine="interpreter", status="ok", checked=len(vectors))
    end[unit+"s"] = len(vectors)
    require(vectors and trace[-1] == end, "wrong engine or incomplete replay")
    for i, (sample, line) in enumerate(zip(trace[:-1], vectors, strict=True), 1):
        expected = json.loads(line)
        require(sample[unit] == i and sample["after"] == expected["expect"]
                and sample.get("before") == expected.get("before"), f"wrong {unit} {i}")
    hashes = {k: sha256(v.encode() if isinstance(v, str) else encoded(normalize(v))).hexdigest()
              for k, v in data.items()}
    return dict(artifacts=hashes, trace=sha256(encoded(trace)).hexdigest(),
                inputs=digest(work/"inputs.jsonl"), **end), data["ir"]


def prepare(work, fixture, names):
    root = HERE.parent/fixture
    shutil.copytree(root, work, ignore=shutil.ignore_patterns("__pycache__"))
    if fixture == "stage39hold/project":
        (work/"inputs.jsonl").write_text("".join(json.dumps(row)+"\n" for row in oracle.rows()))
    else:
        shutil.copyfile(root/"events.jsonl" if fixture == "stage15" else VECTORS, work/"inputs.jsonl")
    for name in names:
        path = work/name
        lines = path.read_bytes().decode().split("\n")
        path.write_bytes("\n".join(("  "+s) if s else s for s in lines).encode())


def compare(compiler, work, fixture, names):
    prepare(work, fixture, names)
    manifest = work/"xumi.toml"
    logical, events = fixture.startswith("logical_project"), fixture != "stage39hold/project"
    if logical:
        build(manifest, compiler, write_lock=True)
    original, ir = snapshot(compiler, work, events)
    untouched = {p: digest(p) for p in work.rglob("*") if p.is_file() and p.relative_to(work).as_posix() not in names}
    edits = {}
    for name in names:
        path = work/name
        raw = path.read_bytes()
        cmd = [sys.executable, "-m", "xumi_tools", "editor", "fmt", "--compiler", compiler,
               "--project", manifest, "--write", path]
        subprocess.run(cmd, check=True, timeout=30)
        final = path.read_bytes()
        require(raw != final and format_text(final.decode()).encode() == final, f"non-idempotent: {name}")
        for old, new in zip(raw.decode().split("\n"), final.decode().split("\n"), strict=True):
            require(TOKEN.findall(old) == TOKEN.findall(new) and old.endswith("\r") == new.endswith("\r"),
                    f"changed tokens, comment or EOL: {name}")
        edits[name] = dict(before=sha256(raw).hexdigest(), after=sha256(final).hexdigest())
    require(untouched == {p: digest(p) for p in work.rglob("*") if p.is_file()
                          and p.relative_to(work).as_posix() not in names}, "other files changed")
    formatted, shifted = snapshot(compiler, work, events)
    require(original == formatted and ir != shifted and normalize(ir) == normalize(shifted),
            f"roundtrip mismatch: {fixture}")
    if logical:
        try:
            build(manifest, compiler, locked=True)
        except ProjectError as exc:
            require(exc.code == "E_LOCK", str(exc))
            original["stale"] = exc.code
        else:
            raise ValueError("accepted stale dependency lock")
        require(untouched[work/"xumi.lock"] == digest(work/"xumi.lock"), "lock was overwritten")
    return dict(**original, edits=edits)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xumi"))
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    report = dict(compiler=digest(compiler), cases={})
    with TemporaryDirectory() as root:
        shutil.copytree(VECTORS.parent, Path(root)/"examples/stage10")
        for fixture, names in CASES.items():
            result = compare(compiler, Path(root)/"experiments"/fixture, fixture, names)
            report["cases"][fixture] = result
            print(fixture, len(names), "files", result["checked"], "checked")
    require(report["compiler"] == digest(compiler), "compiler changed during run")
    if args.compare:
        archive = json.loads((HERE/"results.json").read_bytes())
        print("different compiler", report["compiler"] != archive["compiler"])
        require(report["cases"] == archive["cases"], "changed checks")
    if args.out:
        args.out.write_bytes(encoded(report))


if __name__ == "__main__":
    main()
