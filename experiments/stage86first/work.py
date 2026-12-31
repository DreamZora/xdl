"""Replay all four combinations with index and summary markers, without clocks."""
import argparse
import gzip
import json
import os
from pathlib import Path
from shutil import copy2, copytree
import signal
import subprocess
from tempfile import TemporaryDirectory

from xumi_tools.coverage import require
from xumi_tools.project import digest, encoded
from ..stage74edits.measure import timeout
from ..stage74probe import replace_once
from ..stage86edits import Design, SYSTEMS, sha
from ..stage86reuse.count import record
from ..stage86session import HERE as PRIOR
from ..stage86session.build import confirm as prior
from . import HERE
from .build import confirm


CASES = {"86e": (0, 0), "index": (1, 0), "defer": (0, 1), "86f": (1, 1)}
JOIN = "let clean = old.map(|b| next.unchanged(b)).unwrap_or_default();"


def instrument(text):
    # Mark only real index construction and actual transfers, not lookup attempts.
    text = replace_once(text, "let by_path: BTreeMap", 'eprintln!("?index"); let by_path: BTreeMap')
    text = replace_once(text, "self.cones.insert(key.clone(), Arc::clone(summary));",
                        'eprintln!("+{key}"); self.cones.insert(key.clone(), Arc::clone(summary));')
    if "enum Revision {" in text:
        text = replace_once(text, "next.sources = sources;", 'eprintln!("?edit"); next.sources = sources;')
        text = replace_once(text, "next.sources.clone_from", 'eprintln!("?same"); next.sources.clone_from')
    return replace_once(text, "let mut result = hit.clone();", 'eprintln!("?hit"); let mut result = hit.clone();')


def collect(old, new, out):
    prior(old)
    confirm(new)
    out.mkdir(parents=True)
    for name in ("Cargo.toml", "Cargo.lock", "build.rs"):
        copy2(new / name, out / name)
    for name in ("src", "examples"):
        copytree(new / name, out / name)
    session = out / "src/session/v1.rs"
    session.write_text(replace_once(session.read_text(), "out.flush()?;", 'out.flush()?; eprintln!(".");'))
    sources = [(root / "src/project.rs").read_text().split(JOIN) for root in (old, new)]
    require(all(len(parts) == 2 for parts in sources), "unexpected split")
    env = dict(os.environ, CARGO_TARGET_DIR=str(out / "target"))
    result = {}
    for name, (index, defer) in CASES.items():
        code = JOIN.join([sources[index][0], sources[defer][1]])
        (out / "src/project.rs").write_text(instrument(code))
        subprocess.run(["cargo", "build", "--locked", "--offline", "--bin", "xdl", "-j4"],
                       env=env, cwd=out, check=True)
        binary = out / "target/debug/xdl"
        with TemporaryDirectory() as tmp:
            rows = {n: record(binary, Path(tmp)/n, Design(n), repeat=True) for n in SYSTEMS}
        result[name] = dict(source=sha(code.encode()), instrumented=sha(instrument(code).encode()), rows=rows)
    return result


def verify(data):
    require(data.keys() == CASES.keys(), "missing combination")
    baseline = json.loads(gzip.decompress((HERE / "checks.json.gz").read_bytes()))["regular"]["counts"]
    for name, (index, defer) in CASES.items():
        entry = data[name]
        if index == defer:
            build = json.loads(((PRIOR, HERE)[index] / "build.json").read_bytes())
            require(entry["source"] == build["changed"]["src/project.rs"], "different source")
        require(entry["rows"].keys() == SYSTEMS.keys(), "missing workload")
        for system, rows in entry["rows"].items():
            require(rows.keys() == baseline[system].keys(), "wrong sequence")
            for key, row in rows.items():
                step = key.removeprefix("again_")
                require(row["response"] == baseline[system][key]["response"], "changed output")
                markers = row["markers"]
                if step in ("check", "repeat", "sources", "repair"):
                    path = "?hit"
                elif not index or step == "initial":
                    path = "?index"
                elif step.startswith("image"):
                    path = "?same"
                else:
                    path = "?edit"
                require(markers[:1] == [path] and all(t.startswith("+") for t in markers[1:]),
                        (system, name, key, "wrong index", markers))
                if step == "error":
                    expected = 0 if defer else {"r6c": 1, "n4b": 2}[system]
                    require(len(markers) == 1 + expected, "wrong early transfer count")
                else:
                    other = data["86e"]["rows"][system][key]["markers"]
                    require(markers[1:] == other[1:], "lost or reordered summary")
    for field in ("source", "instrumented"):
        require(len({x[field] for x in data.values()}) == 4, "duplicate experiment")
    return sum(len(rows) for e in data.values() for rows in e["rows"].values())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for option in ("old", "new", "out"):
        cli.add_argument("--" + option, type=Path)
    args = cli.parse_args()
    if all(vars(args).values()):
        folder = args.out.resolve()
        require((HERE.parents[1] / "target").resolve() in folder.parents, "use target/")
        signal.signal(signal.SIGALRM, timeout)
        result = collect(args.old.resolve(), args.new.resolve(), folder)
        path = folder / "work.json.gz"
        path.write_bytes(gzip.compress(encoded(result), mtime=0))
    elif not any(vars(args).values()):
        path = HERE / "work.json.gz"
    else:
        cli.error("supply --old --new --out together")
    require(digest(path) == "0cf3c14934e6d7b3771e60bb4c2900d21e62d17ec7d0cfefcfbc7a22cd49f255",
            "probe or trace changed")
    print(verify(json.loads(gzip.decompress(path.read_bytes()))), "replies", digest(path))
