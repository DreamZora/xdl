"""Static stage74 example on a throwaway copy of production B, plus public CLI faults."""
import argparse
import json
import os
from pathlib import Path
from shutil import copyfile, copytree
import subprocess
import sys
from tempfile import TemporaryDirectory

from . import HERE
from .build import binary, identity
from ..stage72 import encode, require
from ..stage74probe import digest, MISSING, instrument, replace_once
from ..stage74probe.verify import inputs
from ..stage83legacy import read
from ..stage83legacy.manifest import build_identity

TARGET = "x86_64-unknown-linux-gnu"
REFERENCE = read(HERE.parent / "stage74probe/results.json")


def files(folder):
    return {str(p.relative_to(folder)): digest(p) for p in folder.rglob("*")
            if p.is_file() and (p.suffix == ".rs" or p.name in ("Cargo.lock", "Cargo.toml"))}


def build(root, out, receipt, original):
    # Use the existing guarded instrumentation. Supply an explicit target so
    # crt-static applies to the example and not to Cargo's host proc-macros.
    work = out / "snapshot"
    work.mkdir(parents=True)
    for name in ("build.rs", "Cargo.toml", "Cargo.lock"):
        copyfile(root / "B" / name, work / name)
    for name in ("src", "examples"):
        copytree(root / "B" / name, work / name)
    require(files(work) == original["original"], "wrong source or example")
    project = work / "src/project.rs"
    example = work / "examples/stage74.rs"
    project.write_text(instrument(project.read_text()))
    example.write_text(replace_once(example.read_text(), MISSING, "Ok(xdl::project::phases74())"))
    env = dict(os.environ, RUSTFLAGS=receipt["flags"].format(root=work))
    env.pop("CARGO_ENCODED_RUSTFLAGS", None)
    subprocess.run(["cargo", "build", "--offline", "--release", "--locked", "--example", "stage74",
                    "--target", TARGET, "--target-dir", out, "-j4"], cwd=work, check=True, env=env)
    probe = out / TARGET / "release/examples/stage74"
    (out / "probe.json").write_bytes(encode(dict(original, binary=digest(probe))))


def guard(root, out, probe, receipt, original):
    require(receipt == identity(root, production=True), "build changed")
    require(digest(probe) == "549b3bd3afac4d86f8ddf0cf5b6ed54b5f79ce01373d3aacf8361dd58cf81d57",
            "different static probe binary")
    require(read(out / "probe.json") == dict(original, binary=digest(probe)), "probe changed")
    expected = original["original"].copy()
    expected["src/project.rs"] = original["project"]
    expected["examples/stage74.rs"] = original["probe"]
    require(files(out / "snapshot") == expected, "unaccounted source change")
    elf = subprocess.check_output(["readelf", "-d", "-l", probe])
    require(b"INTERP" not in elf and b"NEEDED" not in elf, "probe not static")


def public_and_bad_inputs(work, compiler, probe):
    errors = {}
    for name, case, args in inputs(work, compiler):
        (work / "case.json").write_bytes(encode(case))
        source = work / "checked.jsonl"
        with source.open() as rows:
            first, second = (json.loads(next(rows)) for _ in range(2))
        errors[name] = []
        events = case["events"]
        require(events == (name == "r8"), "wrong event mode")
        mode = "--events" if events else "--sim"
        for phase, row, prior in (("expect", first, []), ("before", second, [first])):
            if phase not in row:
                continue
            signal = next(iter(row[phase]))
            value = row[phase][signal]
            bad = {**row, phase: {**row[phase], signal: value ^ 1}}
            source.write_text("".join(json.dumps(item) + "\n" for item in prior + [bad]))
            actual = subprocess.run([*args, mode, source, "--batch-size", "64"], capture_output=True,
                                    cwd=work, timeout=90)
            at = "event 1" if events else ("sample 1 phase=after" if not prior else "sample 2 phase=before")
            marker = f"E_MISMATCH: {at} signal={signal} expected={value ^ 1} actual={value}"
            require(actual.returncode == 1 and marker in actual.stderr.decode(), (name, marker, actual.stderr[:420]))
            require([json.loads(line) for line in actual.stdout.splitlines()] ==
                    ([dict(sample=1, before=None, after=first["expect"])] if prior else []), (name, "prefix"))
            errors[name].append(marker)
        key = next(iter(first["inputs"]))
        negative = {**first, "inputs": {**first["inputs"], key: -1}}
        for data, marker in (("", "empty vector stream"), (json.dumps(negative) + "\n", "invalid unsigned value")):
            source.write_text(data)
            actual = subprocess.run([probe, "case.json", "checked.jsonl"], capture_output=True,
                                    cwd=work, timeout=90)
            require(actual.returncode == 1 and marker in actual.stderr.decode() and not actual.stdout,
                    (name, marker, actual.stderr[:240]))
            errors[name].append(marker)
    return errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("build", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    options = parser.parse_args()
    root, out = options.build.resolve(), options.out.resolve()
    require((HERE.parents[1] / "target").resolve() in out.parents and
            all(not out.is_relative_to(root / k) for k in "AB"),
            "use a separate probe directory under target/")
    compiler = binary(root, "B")
    receipt = identity(root, production=True)
    original = build_identity(receipt["commit"])
    require(receipt["programs"]["B"] == digest(compiler), "wrong CLI")
    if not options.verify_only:
        out.mkdir(parents=True)
        build(root, out, receipt, original)
    probe = out / TARGET / "release/examples/stage74"
    guard(root, out, probe, receipt, original)
    print("Checking CLI", digest(compiler), "and static probe", digest(probe), flush=True)
    for module, extra, dest in (("stage74probe.verify", ["--probe", probe], "verify.json"),
                                ("stage74systems", [], "systems.json")):
        raw = subprocess.check_output([sys.executable, "-B", "-m", f"experiments.{module}",
                                       "--compiler", compiler, *extra], timeout=300)
        if module == "stage74systems":
            expected = dict(read(HERE.parent / "stage74systems/short.json"), compiler=digest(compiler))
        else:
            expected = dict(REFERENCE, compiler=digest(compiler), probe=digest(probe))
        require(json.loads(raw) == expected, ("historical mismatch", module))
        if not options.verify_only:
            (out / dest).write_bytes(raw)
        require(read(out / dest) == expected, "archive mismatch")
    with TemporaryDirectory() as tmp:
        faults = public_and_bad_inputs(Path(tmp), compiler, probe)
    cases = REFERENCE["cases"]
    require(len(cases) == 14 and faults.keys() == cases.keys() and
            all(len(errors) == cases[name]["rejected"] + 2 for name, errors in faults.items()), "missing faults")
    if not options.verify_only:
        (out / "faults.json").write_bytes(encode(faults))
    require(read(out / "faults.json") == faults, "fault reply mismatch")
    guard(root, out, probe, receipt, original)
    print("rows", sum(c["rows"] for c in cases.values()), "probe rejects",
          sum(c["rejected"] for c in cases.values()), "extra negative checks", sum(map(len, faults.values())))
    for name in ("probe.json", "verify.json", "systems.json", "faults.json"):
        print(name, digest(out / name))


if __name__ == "__main__":
    main()
