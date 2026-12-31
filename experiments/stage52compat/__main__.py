"""Replay fixed pre-52 inputs with one compiler, optionally comparing each reply to a second one."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from experiments.legacy_release import ROOT as V1
from xumi_tools.project import digest, resolve
from ..stage13 import MASK_BEFORE
from .names import FORMS, RESERVED, WORDS, prepare

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INPUTS = HERE / "inputs.txt"
MASK_CHANGES = HERE / "mask78.json"
FRONT = ["ir", "signature", "timing", "sources"]
OUTPUT = ["sv", "v", "rtlil", "gates"]
FULL = FRONT + OUTPUT + ["map", "netmap"]


def requests(compiler, work):
    # Preserve the relative paths in all 441 historical requests, including
    # project files that reference both experiments and the pre-split library.
    root = work / "inputs"
    root.mkdir()
    for name in ("examples", "stdlib"):
        shutil.copytree(V1 / name, root / name)
    script = Path("experiments/sta_probe/demo.tcl")
    (root / script.parent).mkdir(parents=True)
    shutil.copyfile(ROOT / script, root / script)
    lines = INPUTS.read_text().splitlines()
    folders = {Path(line.split()[0]).parts[1] for line in lines
               if line.startswith("experiments/") and line.split()[0].endswith(".toml")}
    for folder in folders:
        path = Path("experiments") / folder
        shutil.copytree(ROOT / path, root / path)
    for line in lines:
        for arg in line.split():
            path = Path(arg.split("=")[-1])
            if path.parts[0] == "experiments" and path.parts[1] not in folders:
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, root / path)
    for line in lines:
        path, *args = line.split()
        if path.endswith(".toml"):
            p = resolve(root / path, compiler=compiler)
            req = dict(top=p.relative(p.source), params=p.params, libs=[p.relative(q) for q in p.libs],
                       timing=[p.relative(q) for q in p.timing], images=p.image_paths(),
                       libraries=p.library_paths())
            yield "project", path, p.manifest.parent, dict(req, emit=FULL), None
            mode = "events" if args else "sim"
            for key, test in p.tests.items():
                yield mode, f"{path}/{key}", p.manifest.parent, {**req, mode: p.relative(test)}, None
            continue
        req = dict(top=path, libs=[a for a in args if "=" not in a],
                   libraries=dict(a.split("=", 1) for a in args if "=" in a))
        if path.endswith("/clocked.xdl"):
            yield "clocked", path, root, dict(req, emit=FRONT), "E_CONST"
            continue
        yield "source", path, root, dict(req, emit=FRONT), None
        if path == "examples/clocks/both.xdl":
            yield "both", path, root, dict(req, emit=OUTPUT), "E_TARGET"
        else:
            yield "output", path, root, dict(req, emit=OUTPUT), None
    for role in FORMS:
        for word in (*WORDS, *RESERVED):
            req = prepare(work, role, word)
            error = "E_NAME" if word in RESERVED and role != "key" else None
            label = "reserved" if word in RESERVED else "names"
            yield label, f"{role}/{word}", work, dict(req, emit=FULL), error


def run(compiler, cwd, request, error, label):
    raw = subprocess.run([compiler, "--session-v1"], cwd=cwd, capture_output=True, timeout=45,
                         input=(json.dumps(dict(version=1, **request))+"\n").encode())
    if raw.returncode != int(error is not None) or raw.stderr:
        raise ValueError(f"{label}: exit {raw.returncode}: {raw.stderr[:200]!r} {raw.stdout[:400]!r}")
    reply = json.loads(raw.stdout)
    if error:
        valid = reply["ok"] is False and reply["diagnostic"]["code"] == error
    elif "emit" in request:
        valid = reply["ok"] is True and set(reply["artifacts"]) == set(request["emit"])
    else:
        mode = "sim" if "sim" in request else "events"
        count = len((cwd / request[mode]).read_bytes().splitlines())
        unit = "samples" if mode == "sim" else "events"
        valid = (reply["ok"] is True and count > 0 and len(reply["trace"]) == count + 1
                 and reply["trace"][-1] == dict(engine="interpreter", status="ok", checked=count, **{unit: count}))
    if not valid:
        raise ValueError(f"{label}: unexpected result {raw.stdout[:400]!r}")
    return raw.stdout


def replay(compiler, baseline=None, *, compare=False):
    counts = Counter()
    hashes = defaultdict(sha256)
    changes = {}
    with TemporaryDirectory() as tmp:
        # Run each affected request against both libraries at identical relative
        # paths. The pre-52 group checksums still come from the original bytes.
        if compare:
            rc1 = Path(tmp) / "rc1"
            expected = json.loads(MASK_CHANGES.read_bytes())
            clients = {label.split("/", 1)[1] for label in expected}
            for folder in ("examples/imports", "examples/std", "stdlib"):
                shutil.copytree(V1 / folder, rc1 / folder)
            shutil.copyfile(MASK_BEFORE, rc1 / "stdlib/trial/XMaskMerge.xdl")
        for group, key, cwd, request, error in requests(compiler, Path(tmp)):
            label = f"{group}/{key}"
            reply = run(compiler, cwd, request, error, label)
            if compare and key in clients and group in ("source", "output"):
                current, cwd = reply, rc1
                reply = run(compiler, cwd, request, error, label)
                if reply != current:
                    changes[label] = [sha256(r).hexdigest() for r in (reply, current)]
            if baseline:
                # The old clocked drafts already failed before static if existed.
                old = run(baseline, cwd, request, "E_SYNTAX" if group == "clocked" else error, label)
                if group != "clocked" and old != reply:
                    raise ValueError(f"{label}: differs from baseline")
            hashes[group].update(key.encode() + b"\0" + sha256(reply).digest())
            counts[group] += 1
        if compare and changes != expected:
            bad = [k for k in changes.keys() | expected.keys() if changes.get(k) != expected.get(k)]
            raise ValueError(f"unexpected XMaskMerge differences: {sorted(bad)}")
    return dict(inputs=digest(INPUTS), counts=counts, hashes={k: h.hexdigest() for k, h in hashes.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", type=Path, default=Path("target/release/xdl"))
    parser.add_argument("--baseline", type=Path, help="optional pre-52 binary for byte-level comparisons")
    parser.add_argument("--compare", action="store_true", help="check archived groups and F47 source/output changes")
    args = parser.parse_args()
    compiler = args.compiler.resolve(strict=True)
    baseline = args.baseline.resolve(strict=True) if args.baseline else None
    result = replay(compiler, baseline, compare=args.compare)
    if args.compare:
        expected = json.loads((HERE / "results.json").read_text())["result"]
        if result != expected:
            changed = [k for k, v in expected["hashes"].items() if result["hashes"].get(k) != v]
            raise ValueError(f"compatibility archive changed, differing groups: {changed}")
    print(json.dumps(dict(compiler=digest(compiler), baseline=digest(baseline) if baseline else None,
                          result=result), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
