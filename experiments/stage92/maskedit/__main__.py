"""Replay unmodified first and final submissions against the sealed ternary vectors."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from experiments.evidence_output import new_report, save_report
from experiments.narrow_fix.levels import masks
from experiments.stage78lang.replay import digest, fingerprint, require
from experiments.stage92.mask.replay import run
from .hardware import hardware
from . import FORMS, HERE, LIBRARY, ROOT, WIDTHS, trace

ARCHIVE = HERE / "results.json"
FREEZE, OPTIMIZED = "45d70f81", "4cb40083"
REVISIONS = {"manual": ("bd8ab41e", "70d5f511"), "reuse": ("4a4c4c64", "6424f47a")}
SOURCE = "PatchRegister.xdl"


def history():
    def unchanged(rev, path, suffix=b""):
        entry = f"{rev}:{path.relative_to(ROOT)}"
        require(subprocess.check_output(["git", "show", entry], cwd=ROOT) == path.read_bytes() + suffix, entry)

    def ancestor(before, after):
        subprocess.run(["git", "merge-base", "--is-ancestor", before, after], cwd=ROOT, check=True)

    ancestor(OPTIMIZED, FREEZE)
    for name in ("XMaskMerge.xdl", "bits.xdl"):
        unchanged(OPTIMIZED, LIBRARY / "std" / name)
    for name in ("task.md", SOURCE + ".in", "__init__.py", "vectors.json"):
        unchanged(FREEZE, HERE / name)
    for form, (first, last) in REVISIONS.items():
        ancestor(FREEZE, first)
        ancestor(first, last)
        unchanged(first, HERE / form / SOURCE)
        for name in (SOURCE, "first.txt", "note.md"):
            # The original manual log has an extra empty stderr line at EOF.
            suffix = b"\n" if (form, name) == ("manual", "first.txt") else b""
            unchanged(last, HERE / form / name, suffix)
    expected = json.loads((HERE / "vectors.json").read_bytes())
    for w in WIDTHS:
        require(fingerprint(list(trace(w))) == expected[str(w)], w)


def interpreted(work, exe, w, path, flags, rows, notice):
    payload = []
    for pins, _ in rows:
        values = {k: int(pins[k]) for k in ("clk", "rst", "apply")}
        for name, src in (("a", "data"), ("b", "mask")):
            p = masks(pins[src])
            values[name], values[name + "x"] = p["value"], (1 << w) - 1 - p["known"]
        payload.append(json.dumps(dict(inputs=dict(values, store=0))))
    (work / "stimuli.jsonl").write_text("\n".join(payload) + "\n")
    raw = run(work, exe, HERE / "Observe.xum", "--lib", path, *flags, "--events", "stimuli.jsonl",
              "--known-bits", "--batch-size", "128", notice=notice)
    records = [json.loads(line) for line in raw.splitlines()]
    require(records.pop() == dict(engine="interpreter", events=len(rows), checked=0, status="ok"), w)
    for event, (item, (pins, want)) in enumerate(zip(records, rows, strict=True), 1):
        expected = dict(want, seen_data=pins["data"], seen_mask=pins["mask"])
        require(item["event"] == event and item["after"] == {k: masks(v) for k, v in expected.items()},
                (w, event, expected, item))


def mapping(work, cmd, form, path, notice):
    data = json.loads(run(work, *cmd, "--emit", "map", notice=notice))
    dut = data["definitions"]["PatchRegister"]
    require(data["sources"][str(path)] == digest(path), path)
    require(set(dut["instances"]) == ({"patch"} if form == "reuse" else set()), form)
    checked = {k: dut["signals"][k] for k in ("stored", "receipt", "word", "changed")}
    if form == "reuse":
        child = dut["instances"]["patch"]
        child_path = LIBRARY / "std/XMaskMerge.xdl"
        require(data["definitions"][child["definition"]]["source"] == str(child_path)
                and data["sources"][str(child_path)] == digest(child_path), child_path)
        for name, actual in (("prior", "stored"), ("replacement", "data"), ("mask", "mask")):
            pin = child["pins"][name]
            require(pin["references"] == [actual], pin)
            checked[name] = pin
        for reg, ref in (("stored", "patch.merged"), ("receipt", "patch.changed")):
            require(ref in checked[reg]["drivers"]["next"]["references"], ref)
    else:
        checked.update({name: dut["signals"][name] for name in ("keep", "merged", "delta")})
    texts = {fmt: run(work, *cmd, "--emit", fmt, notice=notice).splitlines() for fmt in ("sv", "v")}
    texts["source"] = path.read_text().splitlines()
    for key, item in checked.items():
        for kind, lines in texts.items():
            pos = item[kind]
            require(lines[pos["line"] - 1][pos["column"] - 1:pos["end_column"] - 1] == key,
                    (key, kind, pos))
    return {k: v["source"]["line"] for k, v in checked.items()}


def score(exe, form, width):
    path = HERE / form / SOURCE
    flags = ["--library-root", LIBRARY.relative_to(ROOT)] if form == "reuse" else []
    flags += ["-P", f"W={width}"]
    notice = form == "reuse" and width == 65
    first = (path.parent / "first.txt").read_text()
    # Repeat the original invocation with the same relative paths and compare the entire IR.
    raw = run(ROOT, exe, path.relative_to(ROOT), *flags, "--emit", "ir", notice=notice)
    ir = sha256(raw.encode()).hexdigest()
    require(ir in first, (form, width, ir))
    flags = ["--library-root", LIBRARY, *flags[-2:]] if form == "reuse" else flags
    rows = list(trace(width))
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        cmd = [exe, path, *flags]
        source = mapping(work, cmd, form, path, notice)
        interpreted(work, exe, width, path, flags, rows, notice)
        stages = hardware(work, cmd, width, rows, notice, form)
    return dict(events=len(rows), ir=ir, notice=notice, hardware=stages, source=source)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--compiler", type=Path, default=ROOT / "target/stage92/post/release/xdl")
    cli.add_argument("--write", type=new_report, metavar="NEW_FILE")
    args = cli.parse_args()
    history()
    exe = args.compiler.resolve(strict=True)
    data = dict(compiler=digest(exe), module=digest(LIBRARY / "std/XMaskMerge.xdl"),
                vectors=json.loads((HERE / "vectors.json").read_bytes()), submissions={})
    for form in FORMS:
        path = HERE / form / SOURCE
        count = sum(bool(s.strip()) and not s.lstrip().startswith("//") for s in path.read_text().splitlines())
        cases = {str(w): score(exe, form, w) for w in WIDTHS}
        data["submissions"][form] = dict(revisions=list(REVISIONS[form]), source=digest(path),
                                         caller_lines=count, cases=cases)
    require(digest(exe) == data["compiler"], "compiler changed")
    if args.write:
        save_report(args.write, json.dumps(data, indent=2, sort_keys=True) + "\n")
    else:
        expected = json.loads(ARCHIVE.read_bytes())
        expected["compiler"] = data["compiler"]
        require(data == expected, "results differ from archive")
    print("Two unchanged submissions, 2014 events each, 96 binary proofs. Four-state event mismatches by path:")
    for form, record in data["submissions"].items():
        for w, case in record["cases"].items():
            for fmt, result in case["hardware"].items():
                print(form, w, fmt, {k: v["differences"]["events"] for k, v in result["stages"].items()})


if __name__ == "__main__":
    main()
